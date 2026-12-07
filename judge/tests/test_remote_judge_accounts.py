from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import RemoteAccount
from judge.models.tests.util import create_user
from judge.remote_judge.base import FetchError, RemoteResult
from judge.remote_judge.constants import VERIFY_WINDOW
from judge.remote_judge.registry import get_remote_judge


class RemoteAccountVerificationTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.alice = create_user(username='alice')
        self.bob = create_user(username='bob')
        self.site = get_remote_judge('codeforces')
        self.url = reverse('user_remote_accounts')

        fetch_patcher = patch.object(self.site, 'fetch', return_value=[])
        self.fetch = fetch_patcher.start()
        self.addCleanup(fetch_patcher.stop)

    def _post(self, user, **data):
        self.client.force_login(user)
        return self.client.post(self.url, data)

    def _last_message(self, response):
        # Redirects are not followed, so earlier messages may still be queued in the cookie storage.
        return [str(message) for message in get_messages(response.wsgi_request)][-1]

    def _account(self, user, judge='codeforces'):
        return RemoteAccount.objects.get(user=user.profile, judge=judge)

    def _start(self, user, handle='alice_cf'):
        self._post(user, judge='codeforces', action='start', handle=handle)
        return self._account(user)

    def _verified(self, user, handle='Alice_CF'):
        now = timezone.now()
        return RemoteAccount.objects.create(
            user=user.profile, judge='codeforces', handle=handle, verified_at=now, verify_started_at=now,
            verify_code='4A',
        )

    def _result(self, account, submitted_at, **overrides):
        fields = {
            'remote_id': '100',
            'remote_code': account.verify_code,
            'handle': 'Alice_CF',
            'submitted_at': submitted_at,
            'state': 'DONE',
            'result': 'CE',
            'case_points': 0,
            'case_total': 0,
            'time': None,
            'memory': None,
            'language': 'Python 3',
            'url': 'https://codeforces.com/contest/1/submission/100',
        }
        fields.update(overrides)
        return RemoteResult(**fields)

    def _verify(self, user):
        return self._post(user, judge='codeforces', action='verify')

    def test_get_requires_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response['Location'])

    def test_get_shows_one_block_per_site(self):
        self.client.force_login(self.alice)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([block['key'] for block in response.context['blocks']], ['codeforces', 'atcoder', 'vnoj'])

    def test_get_renders_pending_and_verified_states(self):
        account = self._start(self.alice)
        self._verified(self.bob, handle='bob_cf')
        self.client.force_login(self.alice)
        response = self.client.get(self.url)
        self.assertContains(response, account.verify_code)
        self.assertContains(response, 'Start again')

        self.client.force_login(self.bob)
        response = self.client.get(self.url)
        self.assertContains(response, 'bob_cf')
        self.assertContains(response, 'Unlink')

    def test_start_picks_random_problem_from_pool(self):
        account = self._start(self.alice)
        self.assertIn(account.verify_code, self.site.verify_codes)
        self.assertIsNone(account.verified_at)
        self.assertIsNotNone(account.verify_started_at)
        self.assertEqual(account.handle, 'alice_cf')

    def test_start_again_replaces_pending_attempt(self):
        self._start(self.alice, handle='alice_cf')
        account = self._start(self.alice, handle='alice_new')
        self.assertEqual(RemoteAccount.objects.filter(user=self.alice.profile).count(), 1)
        self.assertEqual(account.handle, 'alice_new')
        self.assertIsNone(account.verified_at)

    def test_start_refused_when_already_verified(self):
        self._verified(self.alice)
        response = self._post(self.alice, judge='codeforces', action='start', handle='other')
        self.assertEqual(self._account(self.alice).handle, 'Alice_CF')
        self.assertIn('Unlink this account', self._last_message(response))

    def test_verify_success_with_compile_error_on_picked_problem(self):
        account = self._start(self.alice)
        submitted_at = account.verify_started_at + timedelta(seconds=30)
        self.fetch.return_value = [self._result(account, submitted_at)]

        self._verify(self.alice)

        account = self._account(self.alice)
        self.assertIsNotNone(account.verified_at)
        self.assertEqual(account.handle, 'Alice_CF')
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.kwargs['since'], account.verify_started_at)
        self.assertEqual(self.fetch.call_args.kwargs['wait'], 5)

    def test_verify_stores_canonical_handle_from_result(self):
        account = self._start(self.alice, handle='ALICE_CF')
        self.fetch.return_value = [self._result(account, account.verify_started_at, handle='alice_cf')]

        self._verify(self.alice)

        self.assertEqual(self._account(self.alice).handle, 'alice_cf')

    def test_verify_refuses_compile_error_before_start(self):
        account = self._start(self.alice)
        self.fetch.return_value = [self._result(account, account.verify_started_at - timedelta(seconds=1))]

        response = self._verify(self.alice)

        self.assertIsNone(self._account(self.alice).verified_at)
        self.assertIn('No compile error', self._last_message(response))

    def test_failed_verify_message_is_shown_on_the_page(self):
        self._start(self.alice)
        self.client.force_login(self.alice)
        response = self.client.post(self.url, {'judge': 'codeforces', 'action': 'verify'}, follow=True)
        self.assertContains(response, 'No compile error from alice_cf on that problem yet.')

    def test_verify_refuses_compile_error_after_window(self):
        account = self._start(self.alice)
        submitted_at = account.verify_started_at + VERIFY_WINDOW + timedelta(seconds=1)
        self.fetch.return_value = [self._result(account, submitted_at)]

        self._verify(self.alice)

        self.assertIsNone(self._account(self.alice).verified_at)

    def test_verify_accepts_compile_error_at_window_end(self):
        account = self._start(self.alice)
        self.fetch.return_value = [self._result(account, account.verify_started_at + VERIFY_WINDOW)]

        self._verify(self.alice)

        self.assertIsNotNone(self._account(self.alice).verified_at)

    def test_verify_refuses_compile_error_on_another_problem(self):
        account = self._start(self.alice)
        other_code = next(code for code in self.site.verify_codes if code != account.verify_code)
        self.fetch.return_value = [
            self._result(account, account.verify_started_at + timedelta(seconds=10), remote_code=other_code),
        ]

        self._verify(self.alice)

        self.assertIsNone(self._account(self.alice).verified_at)

    def test_verify_refuses_non_compile_error_verdict(self):
        account = self._start(self.alice)
        self.fetch.return_value = [
            self._result(account, account.verify_started_at + timedelta(seconds=10), result='WA'),
        ]

        self._verify(self.alice)

        self.assertIsNone(self._account(self.alice).verified_at)

    def test_verify_refuses_handle_verified_by_another_user_case_insensitive(self):
        self._verified(self.bob, handle='Alice_CF')
        account = self._start(self.alice, handle='alice_cf')
        self.fetch.return_value = [
            self._result(account, account.verify_started_at + timedelta(seconds=10), handle='alice_CF'),
        ]

        response = self._verify(self.alice)

        account = self._account(self.alice)
        self.assertIsNone(account.verified_at)
        self.assertIn('already linked to another account', self._last_message(response))

    def test_verify_allows_handle_pending_for_another_user(self):
        account = self._start(self.alice, handle='alice_cf')
        RemoteAccount.objects.create(user=self.bob.profile, judge='codeforces', handle='alice_cf')
        self.fetch.return_value = [self._result(account, account.verify_started_at + timedelta(seconds=10))]

        self._verify(self.alice)

        self.assertIsNotNone(self._account(self.alice).verified_at)

    def test_verify_expired_after_window_and_lag(self):
        account = self._start(self.alice)
        expired_start = timezone.now() - VERIFY_WINDOW - timedelta(seconds=self.site.lag + 60)
        RemoteAccount.objects.filter(pk=account.pk).update(verify_started_at=expired_start)
        self.fetch.return_value = [self._result(account, expired_start + timedelta(seconds=10))]

        response = self._verify(self.alice)

        self.fetch.assert_not_called()
        self.assertIsNone(self._account(self.alice).verified_at)
        self.assertIn('Verification expired', self._last_message(response))

    def test_verify_still_searches_during_lag_after_window(self):
        account = self._start(self.alice)
        started = timezone.now() - VERIFY_WINDOW - timedelta(seconds=1)
        RemoteAccount.objects.filter(pk=account.pk).update(verify_started_at=started)

        response = self._verify(self.alice)

        self.fetch.assert_called_once()
        self.assertIn('No compile error', self._last_message(response))

    def test_verify_throttled_within_30_seconds(self):
        self._start(self.alice)

        first = self._verify(self.alice)
        second = self._verify(self.alice)

        self.assertIn('No compile error', self._last_message(first))
        self.assertIn('Please wait 30 seconds', self._last_message(second))
        self.fetch.assert_called_once()

    def test_verify_throttle_is_per_user(self):
        self._start(self.alice)
        self._start(self.bob)

        self._verify(self.alice)
        response = self._verify(self.bob)

        self.assertIn('No compile error', self._last_message(response))
        self.assertEqual(self.fetch.call_count, 2)

    def test_verify_reports_site_unreachable(self):
        self._start(self.alice)
        self.fetch.side_effect = FetchError('down')

        response = self._verify(self.alice)

        self.assertIsNone(self._account(self.alice).verified_at)
        self.assertIn('not reachable', self._last_message(response))

    def test_verify_without_start_is_refused(self):
        response = self._verify(self.alice)
        self.fetch.assert_not_called()
        self.assertFalse(RemoteAccount.objects.filter(user=self.alice.profile).exists())
        self.assertIn('Start verification first', self._last_message(response))

    def test_unlink_deletes_verified_account(self):
        self._verified(self.alice)
        self._post(self.alice, judge='codeforces', action='unlink')
        self.assertFalse(RemoteAccount.objects.filter(user=self.alice.profile).exists())

    def test_unknown_judge_or_action_changes_nothing(self):
        self._post(self.alice, judge='nowhere', action='start', handle='x')
        self._post(self.alice, judge='codeforces', action='bogus')
        self.assertFalse(RemoteAccount.objects.filter(user=self.alice.profile).exists())
