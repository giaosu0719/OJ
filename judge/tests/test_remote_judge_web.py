from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import Language, RemoteAccount, RemoteSubmission, Submission
from judge.models.tests.util import create_contest, create_contest_participation, create_contest_problem, \
    create_problem, create_user
from judge.remote_judge.constants import REMOTE_LANGUAGE_KEY, SEARCHING


class RemoteWebTestMixin:
    fixtures = ['language_all.json']

    def setUp(self):
        self.alice = create_user(username='alice')
        self.bob = create_user(username='bob')
        # summary and og_image are set so that ProblemDetail does not render OpenGraph markdown (needs latex extra).
        self.problem = create_problem(
            code='cf1234a', is_public=True, remote_judge='codeforces', remote_code='1234A',
            summary='Remote problem.', og_image='https://example.com/og.png',
        )
        self.plain_problem = create_problem(code='plain1', is_public=True, summary='Plain.',
                                            og_image='https://example.com/og.png')
        self.remote_lang, _ = Language.objects.get_or_create(key=REMOTE_LANGUAGE_KEY, defaults={
            'name': 'Remote',
            'short_name': 'Remote',
            'common_name': 'Remote',
            'ace': 'text',
            'pygments': 'text',
            'template': '',
            'info': '',
            'description': 'Submitted on a remote judge.',
            'extension': 'txt',
            'include_in_problem': False,
            'file_only': False,
        })
        self.normal_lang = Language.objects.exclude(key=REMOTE_LANGUAGE_KEY).first()
        self.verify(self.alice)

    def verify(self, user, handle='alice_cf'):
        now = timezone.now()
        return RemoteAccount.objects.create(
            user=user.profile, judge='codeforces', handle=handle, verified_at=now, verify_started_at=now,
            verify_code='4A',
        )

    def make_submission(self, user, status='QU', result=None, language=None, problem=None, date=None):
        submission = Submission.objects.create(
            user=user.profile, problem=problem or self.problem, language=language or self.remote_lang,
            status=status, result=result,
        )
        if date is not None:
            Submission.objects.filter(id=submission.id).update(date=date)
            submission.refresh_from_db()
        return submission

    def make_remote(self, user, state='SEARCHING', **kwargs):
        submission = self.make_submission(user, **kwargs)
        now = timezone.now()
        RemoteSubmission.objects.create(
            submission=submission, judge='codeforces', handle='alice_cf', remote_code='1234A', state=state,
            window_start=now - timedelta(seconds=5), window_end=now + timedelta(seconds=60),
        )
        return submission

    def click_url(self, problem=None):
        return reverse('problem_remote_submit', args=[(problem or self.problem).code])


class ProblemRemoteSubmitTestCase(RemoteWebTestMixin, TestCase):
    def test_requires_login(self):
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response['Location'])

    def test_get_not_allowed(self):
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(self.click_url()).status_code, 405)

    def test_not_remote_problem_is_404(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.click_url(self.plain_problem))
        self.assertEqual(response.status_code, 404)

    def test_403_without_verified_account(self):
        self.client.force_login(self.bob)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 403)
        self.assertIn('error', response.json())
        self.assertFalse(Submission.objects.filter(user=self.bob.profile).exists())

    def test_403_with_unverified_account(self):
        RemoteAccount.objects.create(user=self.bob.profile, judge='codeforces', handle='bob_cf', verify_code='4A')
        self.client.force_login(self.bob)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 403)

    def test_403_when_banned(self):
        self.verify(self.bob, handle='bob_cf')
        self.problem.banned_users.add(self.bob.profile)
        self.client.force_login(self.bob)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 403)
        self.assertIn('error', response.json())
        self.assertFalse(Submission.objects.filter(user=self.bob.profile).exists())

    def test_403_when_contest_limit_reached(self):
        contest = create_contest(key='remote_contest', is_visible=True)
        contest_problem = create_contest_problem(contest=contest, problem=self.problem, max_submissions=1)
        participation = create_contest_participation(contest=contest, user=self.alice)
        self.alice.profile.current_contest = participation
        self.alice.profile.save()
        existing = self.make_submission(self.alice, status='D', result='WA')
        existing.contest_object = contest
        existing.save()
        participation.submissions.create(submission=existing, problem=contest_problem)

        self.client.force_login(self.alice)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 403)
        self.assertIn('error', response.json())
        self.assertEqual(Submission.objects.filter(user=self.alice.profile).count(), 1)

    def test_429_within_rate_limit_window(self):
        self.make_submission(self.alice, status='D', result='AC', date=timezone.now() - timedelta(seconds=10))
        self.client.force_login(self.alice)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 429)
        data = response.json()
        self.assertIn('error', data)
        self.assertGreater(data['retry_after'], 0)
        self.assertLessEqual(data['retry_after'], 60)

    def test_second_click_within_window_is_429(self):
        self.client.force_login(self.alice)
        first = self.client.post(self.click_url())
        self.assertEqual(first.status_code, 200)
        second = self.client.post(self.click_url())
        self.assertEqual(second.status_code, 429)
        self.assertIn('retry_after', second.json())
        self.assertEqual(Submission.objects.filter(user=self.alice.profile, problem=self.problem).count(), 1)

    def test_click_after_window_is_allowed(self):
        self.make_submission(self.alice, status='D', result='AC', date=timezone.now() - timedelta(seconds=120))
        self.client.force_login(self.alice)
        self.assertEqual(self.client.post(self.click_url()).status_code, 200)

    def test_429_when_too_many_pending_submissions(self):
        for _ in range(settings.DMOJ_SUBMISSION_LIMIT):
            self.make_submission(self.alice, status='QU', language=self.normal_lang, problem=self.plain_problem,
                                 date=timezone.now() - timedelta(seconds=300))
        self.client.force_login(self.alice)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 429)
        self.assertNotIn('retry_after', response.json())
        self.assertEqual(Submission.objects.filter(user=self.alice.profile, problem=self.problem).count(), 0)

    def test_pending_remote_rows_count_toward_submission_limit(self):
        for _ in range(settings.DMOJ_SUBMISSION_LIMIT):
            self.make_remote(self.alice, problem=self.plain_problem, date=timezone.now() - timedelta(seconds=300))
        self.client.force_login(self.alice)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 429)

    def test_spam_submission_permission_bypasses_pending_limit(self):
        carol = create_user(username='carol', user_permissions=('spam_submission',))
        self.verify(carol, handle='carol_cf')
        for _ in range(settings.DMOJ_SUBMISSION_LIMIT):
            self.make_submission(carol, status='QU', language=self.normal_lang, problem=self.plain_problem,
                                 date=timezone.now() - timedelta(seconds=300))
        self.client.force_login(carol)
        self.assertEqual(self.client.post(self.click_url()).status_code, 200)

    def test_success_creates_remote_rows(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.click_url())
        self.assertEqual(response.status_code, 200)

        submission = Submission.objects.get(user=self.alice.profile, problem=self.problem)
        self.assertEqual(submission.language.key, REMOTE_LANGUAGE_KEY)
        self.assertEqual(response.json()['submission_url'], reverse('submission_status', args=[submission.id]))

        remote = RemoteSubmission.objects.get(submission=submission)
        self.assertEqual(remote.judge, 'codeforces')
        self.assertEqual(remote.handle, 'alice_cf')
        self.assertEqual(remote.remote_code, '1234A')
        self.assertEqual(remote.state, SEARCHING)


class RemoteSubmissionGuardTestCase(RemoteWebTestMixin, TestCase):
    def test_judge_is_noop_for_remote(self):
        submission = self.make_remote(self.alice)
        with patch('judge.models.submission.judge_submission') as judge_submission:
            submission.judge(force_judge=True, judge_id='anything')
        judge_submission.assert_not_called()

    def test_abort_is_noop_for_remote(self):
        submission = self.make_remote(self.alice)
        with patch('judge.models.submission.abort_submission') as abort_submission:
            submission.abort()
        abort_submission.assert_not_called()

    def test_is_remote_property(self):
        self.assertTrue(self.make_remote(self.alice).is_remote)
        self.assertFalse(self.make_submission(self.alice, language=self.normal_lang,
                                              problem=self.plain_problem).is_remote)

    def test_source_is_404_for_remote(self):
        submission = self.make_remote(self.alice, status='D', result='AC')
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse('submission_source', args=[submission.id])).status_code, 404)

    def test_source_raw_is_404_for_remote(self):
        submission = self.make_remote(self.alice, status='D', result='AC')
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse('submission_source_raw', args=[submission.id])).status_code, 404)

    def test_download_is_404_for_remote(self):
        submission = self.make_remote(self.alice, status='D', result='AC')
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse('submission_source_download', args=[submission.id])).status_code,
                         404)

    def test_diff_excludes_remote(self):
        remote = self.make_remote(self.alice, status='D', result='AC')
        normal = self.make_submission(self.alice, status='D', result='AC', language=self.normal_lang,
                                      problem=self.plain_problem)
        self.client.force_login(self.alice)
        response = self.client.get(reverse('diff_submissions'), {'first_id': remote.id, 'second_id': normal.id})
        self.assertEqual(response.status_code, 404)
        response = self.client.get(reverse('diff_submissions'), {'first_id': normal.id, 'second_id': remote.id})
        self.assertEqual(response.status_code, 404)

    def test_submit_redirects_for_remote_problem(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse('problem_submit', args=[self.problem.code]))
        self.assertRedirects(response, reverse('problem_detail', args=[self.problem.code]),
                             fetch_redirect_response=False)

    def test_resubmit_redirects_for_remote_problem(self):
        submission = self.make_remote(self.alice, status='D', result='AC')
        self.client.force_login(self.alice)
        response = self.client.get(reverse('problem_submit', args=[self.problem.code, submission.id]))
        self.assertRedirects(response, reverse('problem_detail', args=[self.problem.code]),
                             fetch_redirect_response=False)

    def test_submit_still_works_for_normal_problem(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse('problem_submit', args=[self.plain_problem.code]))
        self.assertEqual(response.status_code, 200)


class RemoteProblemAndStatusPageTestCase(RemoteWebTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        # The container used for tests lacks the latex2mathml package required by the markdown 'latex' extra.
        markdown_patcher = patch('judge.jinja2.markdown.markdown2.markdown', return_value='')
        markdown_patcher.start()
        self.addCleanup(markdown_patcher.stop)

    def test_problem_page_shows_submit_button_for_verified_account(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse('problem_detail', args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'remote-submit')
        self.assertContains(response, 'data-record-url="%s"' % self.click_url())
        self.assertContains(response, 'https://codeforces.com/contest/1234/submit/A')
        self.assertContains(response, 'rel="noopener"')

    def test_problem_page_has_no_local_submit_tab(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse('problem_detail', args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'href="#submit"')
        self.assertNotContains(response, 'id="submit"')
        self.assertNotContains(response, 'id="allowed-langs"')

    def test_problem_page_links_account_when_not_verified(self):
        self.client.force_login(self.bob)
        response = self.client.get(reverse('problem_detail', args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-record-url')
        self.assertContains(response, reverse('user_remote_accounts'))

    def test_problem_page_cooldown_after_click(self):
        self.make_submission(self.alice, status='D', result='AC', date=timezone.now() - timedelta(seconds=10))
        self.client.force_login(self.alice)
        response = self.client.get(reverse('problem_detail', args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.context['remote_cooldown'], 0)
        self.assertContains(response, 'data-cooldown="%d"' % response.context['remote_cooldown'])

    def test_status_page_shows_remote_info(self):
        submission = self.make_remote(self.alice, state='JUDGING', status='G')
        RemoteSubmission.objects.filter(submission=submission).update(
            remote_url='https://codeforces.com/contest/1234/submission/99', remote_language='Python 3',
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse('submission_status', args=[submission.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'alice_cf')
        self.assertContains(response, 'https://codeforces.com/contest/1234/submission/99')
        self.assertContains(response, 'Python 3')
        self.assertContains(response, 'Judging on Codeforces')
        self.assertNotContains(response, reverse('submission_source', args=[submission.id]))
        self.assertNotContains(response, 'id="abort-button"')

    def test_status_page_shows_finished_result(self):
        submission = self.make_remote(self.alice, state='DONE', status='D', result='WA')
        Submission.objects.filter(id=submission.id).update(time=0.031, memory=128, points=0, case_points=0,
                                                           case_total=1)
        RemoteSubmission.objects.filter(submission=submission).update(
            remote_id='99', remote_url='https://codeforces.com/contest/1234/submission/99',
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse('submission_status', args=[submission.id]))
        self.assertContains(response, 'sub-result WA')
        self.assertContains(response, 'Wrong Answer')
        self.assertContains(response, '0.031s')
        self.assertContains(response, 'https://codeforces.com/contest/1234/submission/99')

    def test_status_page_has_abandoned_event_case(self):
        submission = self.make_remote(self.alice)
        self.client.force_login(self.alice)
        # The event script is only rendered when the event server has a last message.
        with patch('judge.event_poster.last', return_value=1):
            response = self.client.get(reverse('submission_status', args=[submission.id]))
        self.assertContains(response, "case 'remote-abandoned':")
        self.assertContains(response, 'remote-abandoned-message')

    def test_status_page_stale_remote_shows_error(self):
        submission = self.make_remote(self.alice, state='STALE', status='IE', result='IE')
        Submission.objects.filter(id=submission.id).update(error='Remote site could not be reached')
        self.client.force_login(self.alice)
        response = self.client.get(reverse('submission_status', args=[submission.id]))
        self.assertContains(response, 'Remote site could not be reached')
