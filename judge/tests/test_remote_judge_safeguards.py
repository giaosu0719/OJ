"""Safeguards against remote sites misbehaving and against our own failures (VALIDATION_PLAN_v1, hardening)."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from judge.forms import ProfileForm
from judge.models import Language
from judge.models.remote_judge import RemoteAccount, RemoteSubmission
from judge.models.tests.util import CommonDataMixin, create_user
from judge.remote_judge import ratings as ratings_service, service
from judge.remote_judge.atcoder import AtCoder
from judge.remote_judge.base import FetchError, RemoteJudge, RemoteRating
from judge.remote_judge.constants import RETRY, SEARCHING
from judge.remote_judge.registry import get_remote_judge
from judge.remote_judge.vnoj import VNOJ
from judge.tests.test_remote_judge_service import RemoteJudgeServiceMixin, remote_result


class Site(RemoteJudge):
    key = 'testsite'
    name = 'Test site'


class FakeResponse:
    def __init__(self, status_code=200, text='', data=None):
        self.status_code = status_code
        self.text = text
        self._data = data

    def json(self):
        return self._data


class GuardedTest(SimpleTestCase):
    def setUp(self):
        self.site = Site()
        self.addCleanup(cache.delete, self.site._cooldown_key)
        self.addCleanup(cache.delete, self.site._level_key)
        self.addCleanup(cache.delete, self.site._slot_key)

    def test_unreadable_response_becomes_fetch_error_and_cooldown(self):
        def broken():
            raise KeyError('problem_id')

        with self.assertRaises(FetchError):
            self.site.guarded(broken)
        self.assertTrue(self.site.is_cooling_down())

    def test_fetch_error_passes_through_without_cooldown(self):
        def unreachable():
            raise FetchError('busy')

        with self.assertRaises(FetchError):
            self.site.guarded(unreachable)
        self.assertFalse(self.site.is_cooling_down())

    def test_slot_is_held_a_second_longer_than_the_interval(self):
        with mock.patch('judge.remote_judge.base.cache') as fake_cache:
            fake_cache.add.return_value = True
            self.site.acquire_slot(wait=0)
        self.assertEqual(fake_cache.add.call_args.kwargs['timeout'], 3)

    def test_ratings_stop_when_site_cools_down(self):
        self.site.enter_cooldown('test')
        with mock.patch.object(Site, 'fetch_rating') as fetch_rating:
            self.assertEqual(self.site.fetch_ratings(['a', 'b']), {})
        fetch_rating.assert_not_called()

    def test_ratings_stop_at_deadline(self):
        with mock.patch.object(Site, 'fetch_rating') as fetch_rating:
            self.assertEqual(self.site.fetch_ratings(['a'], deadline=0), {})
        fetch_rating.assert_not_called()


class SiteResponseShapeTest(SimpleTestCase):
    def tearDown(self):
        for site in (AtCoder(), VNOJ()):
            cache.delete(site._cooldown_key)
            cache.delete(site._level_key)

    def test_vnoj_page_without_submissions_table_is_not_an_empty_list(self):
        page = '<html><body><h1>Down for maintenance</h1></body></html>'
        with mock.patch.object(VNOJ, 'http_get', return_value=FakeResponse(text=page)):
            with self.assertRaises(FetchError):
                VNOJ().fetch_checked('alice', ['post'], timezone.now())

    def test_vnoj_empty_submissions_table_is_an_empty_list(self):
        page = '<html><body><div id="submissions-table"></div></body></html>'
        with mock.patch.object(VNOJ, 'http_get', return_value=FakeResponse(text=page)):
            self.assertEqual(VNOJ().fetch_checked('alice', ['post'], timezone.now()), [])

    def test_vnoj_rating_needs_a_profile_page(self):
        with mock.patch.object(VNOJ, 'http_get', return_value=FakeResponse(text='<html><body></body></html>')):
            self.assertEqual(VNOJ().fetch_ratings(['alice']), {})

    def test_atcoder_non_list_response_is_an_error(self):
        with mock.patch.object(AtCoder, 'http_get', return_value=FakeResponse(data={'message': 'error'})):
            with self.assertRaises(FetchError):
                AtCoder().fetch_checked('alice', ['abc300/abc300_a'], timezone.now())


class TickResilienceTest(RemoteJudgeServiceMixin, CommonDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(cache.delete, self.site._cooldown_key)
        self.addCleanup(cache.delete, self.site._level_key)
        self.bob = create_user(username='bob').profile
        RemoteAccount.objects.create(user=self.bob, judge='codeforces', handle='bob', verified_at=timezone.now())

    def test_unreadable_response_is_treated_as_a_failed_fetch(self):
        submission = self.click()
        now = submission.date + timedelta(seconds=16)
        self.site.fetch.side_effect = ValueError('No JSON object could be decoded')

        self.tick(now=now)

        row = self.remote_row(submission)
        self.assertEqual(row.state, SEARCHING)
        self.assertEqual(row.next_check_at, now + RETRY)
        self.assertTrue(self.site.is_cooling_down())

    def test_failing_row_does_not_stop_the_others(self):
        alice_click = self.click()
        bob_click = service.create_click(self.bob, self.problem)
        now = bob_click.date + timedelta(seconds=16)
        self.site.fetch.side_effect = lambda handle, *args, **kwargs: (
            [remote_result(bob_click.date, remote_id='7', handle='bob')] if handle == 'bob' else []
        )
        original_apply = service._apply

        def apply(row, decision, now):
            if row.pk == alice_click.pk:
                raise RuntimeError('bug')
            return original_apply(row, decision, now)

        with mock.patch('judge.remote_judge.service._apply', side_effect=apply), \
                mock.patch('judge.remote_judge.service.finalize_graded_submission'):
            self.tick(now=now)

        self.assertEqual(self.remote_row(alice_click).next_check_at, now + RETRY)
        self.assertEqual(self.remote_row(bob_click).remote_id, '7')

    def test_callbacks_after_commit_are_robust(self):
        with mock.patch('judge.remote_judge.service.transaction.on_commit') as on_commit:
            service.on_commit(print)
        on_commit.assert_called_once_with(print, robust=True)


class RatingsResilienceTest(TestCase):
    def setUp(self):
        cache.delete(ratings_service.LOCK_KEY)
        now = timezone.now()
        self.cf = RemoteAccount.objects.create(user=create_user(username='alice').profile, judge='codeforces',
                                               handle='alice', verified_at=now)
        self.vnoj = RemoteAccount.objects.create(user=create_user(username='bob').profile, judge='vnoj',
                                                 handle='bob', verified_at=now)

    def test_one_site_failing_does_not_stop_the_others(self):
        with mock.patch.object(get_remote_judge('atcoder'), 'fetch_ratings'), \
                mock.patch.object(get_remote_judge('codeforces'), 'fetch_ratings', side_effect=RuntimeError('bug')), \
                mock.patch.object(get_remote_judge('vnoj'), 'fetch_ratings',
                                  return_value={'bob': RemoteRating(1500, 'rate-specialist')}):
            self.assertEqual(ratings_service.refresh_ratings(), 1)
        self.vnoj.refresh_from_db()
        self.assertEqual(self.vnoj.rating, 1500)

    def test_out_of_time_skips_remaining_sites(self):
        with mock.patch.object(get_remote_judge('codeforces'), 'fetch_ratings') as cf, \
                mock.patch.object(get_remote_judge('vnoj'), 'fetch_ratings') as vnoj:
            self.assertEqual(ratings_service.refresh_ratings(time_budget=0), 0)
        cf.assert_not_called()
        vnoj.assert_not_called()


class ProfileFormLanguageTest(CommonDataMixin, TestCase):
    def test_remote_language_is_not_offered(self):
        Language.objects.get_or_create(key='REMOTE', defaults={'name': 'Remote', 'short_name': 'Remote',
                                                               'common_name': 'Remote', 'ace': 'text',
                                                               'pygments': 'text', 'extension': 'txt'})
        form = ProfileForm(instance=self.users['normal'].profile, user=self.users['normal'])
        keys = set(form.fields['language'].queryset.values_list('key', flat=True))
        self.assertNotIn('REMOTE', keys)
        self.assertTrue(keys)


class RemoteRowCleanupTest(RemoteJudgeServiceMixin, CommonDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(cache.delete, self.site._cooldown_key)
        self.addCleanup(cache.delete, self.site._level_key)

    def test_abandon_after_unreadable_window_still_works(self):
        # After the site recovers, a click with no remote submission is still discarded.
        submission = self.click()
        self.site.fetch.side_effect = ValueError('broken')
        self.tick(now=submission.date + timedelta(seconds=16))
        cache.delete(self.site._cooldown_key)

        self.site.fetch.side_effect = None
        self.site.fetch.return_value = []
        self.tick(now=submission.date + timedelta(seconds=120))
        self.assertFalse(RemoteSubmission.objects.filter(submission_id=submission.id).exists())


class PauseSwitchTest(RemoteJudgeServiceMixin, CommonDataMixin, TestCase):
    def test_tick_leaves_paused_site_alone(self):
        submission = self.click()
        with self.settings(REMOTE_JUDGE_PAUSED=['codeforces']):
            self.tick(now=submission.date + timedelta(seconds=16))
        self.site.fetch.assert_not_called()
        self.assertEqual(self.remote_row(submission).attempt, 0)

        self.tick(now=submission.date + timedelta(seconds=16))
        self.site.fetch.assert_called_once()


class PauseSwitchWebTest(CommonDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        from judge.models.tests.util import create_problem
        Language.objects.get_or_create(key='REMOTE', defaults={'name': 'Remote', 'short_name': 'Remote',
                                                               'common_name': 'Remote', 'ace': 'text',
                                                               'pygments': 'text', 'extension': 'txt'})
        self.problem = create_problem(code='cfpause', remote_judge='codeforces', remote_code='4A', is_public=True)
        self.user = self.users['normal']
        RemoteAccount.objects.create(user=self.user.profile, judge='codeforces', handle='normal_cf',
                                     verified_at=timezone.now())
        self.client.force_login(self.user)

    def test_click_refused_and_button_disabled_while_paused(self):
        from django.urls import reverse
        with self.settings(REMOTE_JUDGE_PAUSED=['codeforces']):
            response = self.client.post(reverse('problem_remote_submit', args=['cfpause']))
            self.assertEqual(response.status_code, 503)
            page = self.client.get(reverse('problem_detail', args=['cfpause']))
        self.assertNotContains(page, 'data-record-url')
        self.assertContains(page, 'is paused for now')

    def test_verify_refused_while_paused(self):
        from django.urls import reverse
        with self.settings(REMOTE_JUDGE_PAUSED=['codeforces']), \
                mock.patch.object(get_remote_judge('codeforces'), 'fetch') as fetch:
            response = self.client.post(reverse('user_remote_accounts'), {'judge': 'codeforces', 'action': 'verify'},
                                        follow=True)
        fetch.assert_not_called()
        self.assertContains(response, 'is paused for now')


class AdminSiteWarningTest(SimpleTestCase):
    def test_warns_about_paused_and_cooling_sites(self):
        from judge.admin.remote_judge import warn_about_sites
        vnoj = get_remote_judge('vnoj')
        vnoj.enter_cooldown('test')
        self.addCleanup(cache.delete, vnoj._cooldown_key)
        self.addCleanup(cache.delete, vnoj._level_key)
        request = mock.Mock()
        with self.settings(REMOTE_JUDGE_PAUSED=['codeforces']), \
                mock.patch('judge.admin.remote_judge.messages') as messages:
            warn_about_sites(request)
        texts = [call.args[1] for call in messages.warning.call_args_list]
        self.assertEqual(len(texts), 2)
        self.assertIn('Codeforces is paused', texts[0])
        self.assertIn('VNOJ is not answering', texts[1])
