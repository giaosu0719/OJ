from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from judge.bridge.judge_handler import JudgeHandler
from judge.models import ContestSubmission, Language, Submission, SubmissionSource, SubmissionTestCase
from judge.models.remote_judge import RemoteAccount, RemoteSubmission
from judge.models.tests.util import CommonDataMixin, create_contest, create_contest_participation, \
    create_contest_problem, create_problem, create_user
from judge.remote_judge import service
from judge.remote_judge.base import FetchError, RemoteJudge, RemoteResult
from judge.remote_judge.constants import DONE, JUDGING, QUEUED, SEARCHING, STALE


class FakeSite(RemoteJudge):
    key = 'codeforces'
    name = 'Codeforces'
    min_interval = 2.0
    lists_pending = True
    lag = 15
    search_delays = [15, 30, 75]
    search_deadline = 600

    def __init__(self):
        self.fetch = mock.Mock(return_value=[])


def remote_result(submitted_at, remote_id='100', state=DONE, result='AC', handle='alice', remote_code='1234A',
                  case_points=1.0, case_total=1.0):
    if state != DONE:
        result, case_points, case_total = None, 0.0, 0.0
    return RemoteResult(
        remote_id=remote_id,
        remote_code=remote_code,
        handle=handle,
        submitted_at=submitted_at,
        state=state,
        result=result,
        case_points=case_points,
        case_total=case_total,
        time=0.1 if state == DONE else None,
        memory=1000.0 if state == DONE else None,
        language='GNU C++17',
        url='https://codeforces.com/contest/1234/submission/%s' % remote_id,
    )


class RemoteJudgeServiceMixin:
    def setUp(self):
        cache.delete(service.TICK_LOCK_KEY)
        # language_all.json (loaded by CommonDataMixin) reuses the primary key of the REMOTE row created by the
        # migration, which overwrites it inside the test class. Recreate it the same way the migration does.
        Language.objects.get_or_create(key='REMOTE', defaults={
            'name': 'Remote', 'short_name': 'Remote', 'common_name': 'Remote', 'ace': 'text', 'pygments': 'text',
            'template': '', 'info': '', 'description': 'Submitted on a remote judge.', 'extension': 'txt',
            'include_in_problem': False, 'file_only': False,
        })
        self.site = FakeSite()
        self.profile = create_user(username='alice').profile
        RemoteAccount.objects.create(user=self.profile, judge='codeforces', handle='alice', verified_at=timezone.now())
        self.problem = create_problem(code='cf1234a', remote_judge='codeforces', remote_code='1234A', points=1,
                                      partial=True)

        patchers = {
            'get_remote_judge': mock.patch('judge.remote_judge.registry.get_remote_judge', return_value=self.site),
            'post': mock.patch('judge.event_poster.post'),
            'post_update': mock.patch('judge.judgeapi._post_update_submission'),
        }
        self.mocks = {}
        for name, patcher in patchers.items():
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def click(self, **kwargs):
        return service.create_click(self.profile, self.problem, **kwargs)

    def remote_row(self, submission):
        return RemoteSubmission.objects.get(submission=submission)

    def tick(self, **kwargs):
        # The service posts events and finalises results in transaction.on_commit callbacks.
        with self.captureOnCommitCallbacks(execute=True):
            service.tick(**kwargs)

    def event_types(self):
        return [call.args[1].get('type') for call in self.mocks['post'].call_args_list]


class RemoteServiceTest(RemoteJudgeServiceMixin, CommonDataMixin, TestCase):
    def test_click_creates_rows(self):
        submission = self.click()
        remote = self.remote_row(submission)

        self.assertEqual(submission.status, 'QU')
        self.assertEqual(submission.language.key, 'REMOTE')
        self.assertEqual(submission.source.source, '')
        self.assertEqual(remote.state, SEARCHING)
        self.assertEqual(remote.judge, 'codeforces')
        self.assertEqual(remote.handle, 'alice')
        self.assertEqual(remote.remote_code, '1234A')
        self.assertEqual(remote.window_start, submission.date - timedelta(seconds=5))
        self.assertEqual(remote.window_end, submission.date + timedelta(seconds=60))
        self.assertEqual(remote.next_check_at, submission.date + timedelta(seconds=15))
        self.assertEqual(remote.attempt, 0)
        self.assertIsNone(remote.remote_id)

    def test_click_on_contest_creates_contest_submission(self):
        contest = create_contest(key='remote_click', format_name='icpc')
        contest_problem = create_contest_problem(contest=contest, problem=self.problem)
        participation = create_contest_participation(contest=contest, user=self.profile)

        submission = self.click(contest_problem=contest_problem, participation=participation)

        self.assertEqual(submission.contest_object, contest)
        self.assertEqual(ContestSubmission.objects.get(submission=submission).participation, participation)

    def test_tick_before_due_does_nothing(self):
        submission = self.click()
        self.tick(now=submission.date + timedelta(seconds=1))
        self.site.fetch.assert_not_called()
        self.assertEqual(self.remote_row(submission).state, SEARCHING)

    def test_tick_lock_prevents_second_run(self):
        submission = self.click()
        cache.add(service.TICK_LOCK_KEY, 1, timeout=60)
        try:
            self.tick(now=submission.date + timedelta(seconds=16))
        finally:
            cache.delete(service.TICK_LOCK_KEY)
        self.site.fetch.assert_not_called()

    def test_done_accepted_updates_submission(self):
        submission = self.click()
        self.site.fetch.return_value = [remote_result(submission.date + timedelta(seconds=1))]

        with mock.patch('judge.remote_judge.service.finalize_graded_submission') as finalize:
            self.tick(now=submission.date + timedelta(seconds=16))

        submission.refresh_from_db()
        self.assertEqual(submission.status, 'D')
        self.assertEqual(submission.result, 'AC')
        self.assertEqual(submission.points, 1)
        self.assertEqual(submission.case_points, 1)
        self.assertEqual(submission.case_total, 1)
        self.assertEqual(submission.time, 0.1)
        self.assertEqual(submission.memory, 1000)
        self.assertIsNotNone(submission.judged_date)

        remote = self.remote_row(submission)
        self.assertEqual(remote.state, DONE)
        self.assertEqual(remote.remote_id, '100')
        self.assertEqual(remote.remote_language, 'GNU C++17')
        self.assertIsNone(remote.next_check_at)
        self.assertEqual(SubmissionSource.objects.get(submission=submission).source,
                         'https://codeforces.com/contest/1234/submission/100')

        finalize.assert_called_once()
        self.assertEqual(finalize.call_args.args[0].id, submission.id)
        self.assertEqual(finalize.call_args.kwargs, {'consumed_credit': None})
        self.mocks['post_update'].assert_called_with(mock.ANY, done=True)

    def test_partial_points_formula(self):
        self.problem.partial = False
        self.problem.save()
        submission = self.click()
        self.site.fetch.return_value = [remote_result(submission.date + timedelta(seconds=1), result='WA',
                                                      case_points=0.5, case_total=1.0)]

        with mock.patch('judge.remote_judge.service.finalize_graded_submission'):
            self.tick(now=submission.date + timedelta(seconds=16))

        submission.refresh_from_db()
        self.assertEqual(submission.result, 'WA')
        self.assertEqual(submission.points, 0)

    def test_compile_error_path(self):
        submission = self.click()
        self.site.fetch.return_value = [remote_result(submission.date + timedelta(seconds=1), result='CE',
                                                      case_points=0, case_total=0)]

        with mock.patch('judge.remote_judge.service.finalize_graded_submission') as finalize:
            self.tick(now=submission.date + timedelta(seconds=16))

        submission.refresh_from_db()
        self.assertEqual(submission.status, 'CE')
        self.assertEqual(submission.result, 'CE')
        self.assertEqual(self.remote_row(submission).state, DONE)
        finalize.assert_not_called()
        self.assertIn('compile-error', self.event_types())

    def test_queued_then_judging_then_done(self):
        submission = self.click()
        d = submission.date
        self.site.fetch.return_value = [remote_result(d + timedelta(seconds=1), state=QUEUED)]
        self.tick(now=d + timedelta(seconds=16))

        remote = self.remote_row(submission)
        self.assertEqual(remote.state, QUEUED)
        self.assertEqual(remote.remote_id, '100')
        self.assertEqual(remote.next_check_at, d + timedelta(seconds=76))
        submission.refresh_from_db()
        self.assertEqual(submission.status, 'QU')

        self.site.fetch.return_value = [remote_result(d + timedelta(seconds=1), state=JUDGING)]
        self.tick(now=d + timedelta(seconds=80))
        submission.refresh_from_db()
        self.assertEqual(submission.status, 'G')
        self.assertIn('grading-begin', self.event_types())

        self.site.fetch.return_value = [remote_result(d + timedelta(seconds=1))]
        with mock.patch('judge.remote_judge.service.finalize_graded_submission') as finalize:
            self.tick(now=d + timedelta(seconds=100))
        submission.refresh_from_db()
        self.assertEqual(submission.status, 'D')
        self.assertEqual(submission.result, 'AC')
        finalize.assert_called_once()

    def test_fetch_failure_becomes_stale_after_deadline(self):
        submission = self.click()
        self.site.fetch.side_effect = FetchError('down')

        self.tick(now=submission.date + timedelta(seconds=601))

        remote = self.remote_row(submission)
        self.assertEqual(remote.state, STALE)
        self.assertEqual(remote.stale_reason, 'fetch_failed')
        self.assertIsNone(remote.next_check_at)
        submission.refresh_from_db()
        self.assertEqual(submission.status, 'IE')
        self.assertEqual(submission.result, 'IE')
        self.assertIn('could not be reached', submission.error)
        self.assertIn('internal-error', self.event_types())

    def test_abandon_deletes_submission_and_rows(self):
        contest = create_contest(key='remote_abandon', format_name='icpc')
        contest_problem = create_contest_problem(contest=contest, problem=self.problem)
        participation = create_contest_participation(contest=contest, user=self.profile)
        submission = self.click(contest_problem=contest_problem, participation=participation)
        submission_id = submission.id
        d = submission.date

        self.tick(now=d + timedelta(seconds=16))
        self.assertTrue(Submission.objects.filter(id=submission_id).exists())

        self.tick(now=d + timedelta(seconds=76))
        self.assertFalse(Submission.objects.filter(id=submission_id).exists())
        self.assertFalse(ContestSubmission.objects.filter(submission_id=submission_id).exists())
        self.assertFalse(RemoteSubmission.objects.filter(submission_id=submission_id).exists())
        self.assertFalse(SubmissionSource.objects.filter(submission_id=submission_id).exists())
        self.assertIn('remote-abandoned', self.event_types())

    def test_claimed_remote_id_is_skipped(self):
        first = self.click()
        second = self.click()
        d = first.date
        self.site.fetch.return_value = [
            remote_result(d + timedelta(seconds=1), remote_id='100'),
            remote_result(d + timedelta(seconds=20), remote_id='101'),
        ]

        with mock.patch('judge.remote_judge.service.finalize_graded_submission'):
            self.tick(now=d + timedelta(seconds=80))

        self.assertEqual(self.remote_row(first).remote_id, '100')
        self.assertEqual(self.remote_row(second).remote_id, '101')

    def test_recheck_only_changes_stale_rows(self):
        searching = self.click()
        polling = self.click()
        done = self.click()
        RemoteSubmission.objects.filter(submission=searching).update(state=STALE, stale_reason='fetch_failed',
                                                                     next_check_at=None)
        RemoteSubmission.objects.filter(submission=polling).update(state=STALE, stale_reason='not_listed',
                                                                   remote_id='55', next_check_at=None)
        Submission.objects.filter(id__in=[searching.id, polling.id]).update(status='IE', result='IE', error='x')
        RemoteSubmission.objects.filter(submission=done).update(state=DONE, next_check_at=None)

        rows = RemoteSubmission.objects.filter(submission__in=[searching, polling, done])
        self.assertEqual(service.recheck(rows), 2)

        self.assertEqual(self.remote_row(searching).state, SEARCHING)
        self.assertEqual(self.remote_row(searching).stale_reason, '')
        self.assertIsNotNone(self.remote_row(searching).next_check_at)
        self.assertEqual(self.remote_row(polling).state, JUDGING)
        self.assertEqual(self.remote_row(done).state, DONE)

        searching.refresh_from_db()
        polling.refresh_from_db()
        self.assertEqual(searching.status, 'QU')
        self.assertIsNone(searching.error)
        self.assertEqual(polling.status, 'G')
        self.assertIsNone(polling.result)


class IcpcRemoteScoringTest(RemoteJudgeServiceMixin, CommonDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.contest = create_contest(key='remote_icpc', format_name='icpc', format_config={'penalty': 20})
        self.contest_problem = create_contest_problem(contest=self.contest, problem=self.problem, points=100)
        self.remote_part = create_contest_participation(contest=self.contest, user=self.profile)
        self.bob = create_user(username='bob').profile
        self.bridge_part = create_contest_participation(contest=self.contest, user=self.bob)

    def score(self, participation):
        participation.refresh_from_db()
        return participation.score, participation.cumtime

    def contest_points(self, submission):
        return ContestSubmission.objects.get(submission_id=submission.id).points

    def test_remote_wa_then_ac_matches_bridge(self):
        # Remote side: two clicks, WA then AC, judged through the remote service.
        first = service.create_click(self.profile, self.problem, contest_problem=self.contest_problem,
                                     participation=self.remote_part)
        d1 = first.date
        self.site.fetch.return_value = [remote_result(d1 + timedelta(seconds=1), remote_id='200', result='WA',
                                                      case_points=0, case_total=1)]
        self.tick(now=d1 + timedelta(seconds=16))
        wa_score = self.score(self.remote_part)

        second = service.create_click(self.profile, self.problem, contest_problem=self.contest_problem,
                                      participation=self.remote_part)
        d2 = second.date
        self.site.fetch.return_value = [
            remote_result(d1 + timedelta(seconds=1), remote_id='200', result='WA', case_points=0, case_total=1),
            remote_result(d2 + timedelta(seconds=1), remote_id='201'),
        ]
        self.tick(now=d2 + timedelta(seconds=16))
        remote_score = self.score(self.remote_part)

        # Bridge side: the same two results at the same submission times.
        bridge_first = self.bridge_submission(d1, [('WA', 0, 1)])
        self.assertEqual(self.score(self.bridge_part), wa_score)
        bridge_second = self.bridge_submission(d2, [('AC', 1, 1)])
        bridge_score = self.score(self.bridge_part)

        self.assertEqual(remote_score, bridge_score)
        self.assertEqual(remote_score[0], 100)
        self.assertGreaterEqual(remote_score[1], 20)
        self.assertEqual(self.contest_points(first), 0)
        self.assertEqual(self.contest_points(second), 100)
        self.assertEqual(self.contest_points(bridge_first), 0)
        self.assertEqual(self.contest_points(bridge_second), 100)

    def test_pending_remote_row_does_not_change_scoreboard(self):
        submission = service.create_click(self.profile, self.problem, contest_problem=self.contest_problem,
                                          participation=self.remote_part)
        self.assertEqual(self.score(self.remote_part), (0, 0))
        self.assertEqual(self.contest_points(submission), 0)
        self.assertEqual(submission.status, 'QU')

    def bridge_submission(self, date, cases):
        submission = Submission(user=self.bob, problem=self.problem, language=Language.objects.get(key='CPP17'),
                                status='QU', contest_object=self.contest)
        submission.save()
        Submission.objects.filter(id=submission.id).update(date=date)
        ContestSubmission(submission=submission, problem=self.contest_problem,
                          participation=self.bridge_part).save()
        grade_on_bridge(submission, cases)
        submission.refresh_from_db()
        return submission


def make_bridge_handler():
    handler = JudgeHandler.__new__(JudgeHandler)
    handler.name = 'judge-test'
    handler.judge_address = '127.0.0.1'
    return handler


def grade_on_bridge(submission, cases):
    for index, (status, points, total) in enumerate(cases, 1):
        SubmissionTestCase.objects.create(submission=submission, case=index, status=status, points=points,
                                          total=total, time=0.5, memory=100, batch=None)
    with mock.patch.object(JudgeHandler, '_free_self'), \
            mock.patch.object(JudgeHandler, '_post_update_submission') as post_update, \
            mock.patch('judge.event_poster.post'):
        make_bridge_handler().on_grading_end({'submission-id': submission.id})
    return post_update


class BridgeGradingRegressionTest(CommonDataMixin, TestCase):
    def test_on_grading_end_sets_fields_and_credit(self):
        problem = create_problem(code='bridge_grading', points=1, partial=True)
        profile = create_user(username='carol').profile
        submission = Submission.objects.create(user=profile, problem=problem,
                                               language=Language.objects.get(key='CPP17'))

        with mock.patch.object(Submission, 'update_credit') as update_credit:
            post_update = grade_on_bridge(submission, [('AC', 1, 1), ('WA', 0, 1)])

        submission.refresh_from_db()
        self.assertEqual(submission.status, 'D')
        self.assertEqual(submission.result, 'WA')
        self.assertEqual(submission.points, 0.5)
        self.assertEqual(submission.case_points, 1)
        self.assertEqual(submission.case_total, 2)
        self.assertEqual(submission.time, 0.5)
        self.assertEqual(submission.memory, 100)

        update_credit.assert_called_once_with(1.0)
        post_update.assert_called_once_with(submission.id, 'grading-end', done=True)
