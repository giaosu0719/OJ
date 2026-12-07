from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import RemoteAccount
from judge.models.tests.util import create_user
from judge.remote_judge import ratings as ratings_service
from judge.remote_judge.atcoder import AtCoder
from judge.remote_judge.base import FetchError, RemoteRating, RemoteResult, UNRATED
from judge.remote_judge.codeforces import Codeforces
from judge.remote_judge.registry import get_remote_judge
from judge.remote_judge.vnoj import VNOJ


class FakeResponse:
    def __init__(self, status_code=200, text='', data=None):
        self.status_code = status_code
        self.text = text
        self._data = data

    def json(self):
        return self._data


def cf_user(handle, rating=None, rank=None):
    user = {'handle': handle}
    if rating is not None:
        user.update(rating=rating, rank=rank)
    return user


VNOJ_PROFILE = """<html><body><div class="user-sidebar">
<h2><span class="rating rate-expert user"><a href="/user/example_user">example_user</a></span></h2>
<div><b class="semibold">Rating:</b> <span class="rate-group" title="Expert"><svg class="rate-box rate-expert"
viewBox="0 0 16 16"><circle cx="8" cy="8" r="7"></circle></svg><span class="rating rate-expert">1707</span></span></div>
<div><b class="semibold">Min. rating:</b> <span class="rate-group" title="Pupil"><svg class="rate-box rate-pupil"
viewBox="0 0 16 16"></svg><span class="rating rate-pupil">1267</span></span></div>
</div></body></html>"""

VNOJ_UNRATED_PROFILE = """<html><body><div class="user-sidebar">
<h2><span class="rating rate-none user"><a href="/user/example_user">example_user</a></span></h2>
<div><b>Problems solved: 3</b></div>
</div></body></html>"""


class CodeforcesRatingTest(SimpleTestCase):
    def setUp(self):
        cache.delete(Codeforces()._cooldown_key)

    def test_batch_maps_ranks_to_our_classes(self):
        payload = {'status': 'OK', 'result': [
            cf_user('Alice', 1650, 'expert'), cf_user('bob', 2450, 'grandmaster'), cf_user('carol'),
        ]}
        with mock.patch.object(Codeforces, 'http_get', return_value=FakeResponse(data=payload)) as get:
            ratings = Codeforces().fetch_ratings(['alice', 'bob', 'carol'])

        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs['params'], {'handles': 'alice;bob;carol'})
        self.assertEqual(ratings, {
            'alice': RemoteRating(1650, 'rate-expert'),
            'bob': RemoteRating(2450, 'rate-grandmaster'),
            'carol': UNRATED,
        })

    def test_unknown_rank_gets_neutral_class(self):
        payload = {'status': 'OK', 'result': [cf_user('alice', 1500, 'headquarters')]}
        with mock.patch.object(Codeforces, 'http_get', return_value=FakeResponse(data=payload)):
            self.assertEqual(Codeforces().fetch_ratings(['alice']), {'alice': RemoteRating(1500, 'rate-none')})

    def test_missing_handle_is_dropped_and_batch_repeated(self):
        responses = [
            FakeResponse(400, data={'status': 'FAILED', 'comment': 'handles: User with handle Gone not found'}),
            FakeResponse(data={'status': 'OK', 'result': [cf_user('alice', 1300, 'pupil')]}),
        ]
        with mock.patch.object(Codeforces, 'http_get', side_effect=responses) as get:
            ratings = Codeforces().fetch_ratings(['alice', 'gone'])

        self.assertEqual(get.call_args_list[1].kwargs['params'], {'handles': 'alice'})
        self.assertEqual(ratings, {'alice': RemoteRating(1300, 'rate-pupil')})

    def test_other_failure_returns_nothing(self):
        with mock.patch.object(Codeforces, 'http_get', side_effect=FetchError('codeforces is cooling down')) as get:
            self.assertEqual(Codeforces().fetch_ratings(['alice', 'bob']), {})
        self.assertEqual(get.call_count, 1)

    def test_failure_naming_a_handle_outside_the_batch_stops(self):
        error = {'status': 'FAILED', 'comment': 'handles: User with handle someone_else not found'}
        with mock.patch.object(Codeforces, 'http_get', return_value=FakeResponse(400, data=error)) as get:
            self.assertEqual(Codeforces().fetch_ratings(['alice']), {})
        self.assertEqual(get.call_count, 1)

    def test_profile_url(self):
        self.assertEqual(Codeforces().profile_url('Alice'), 'https://codeforces.com/profile/Alice')


class AtCoderRatingTest(SimpleTestCase):
    def fetch(self, data):
        with mock.patch.object(AtCoder, 'http_get', return_value=FakeResponse(data=data)) as get:
            return AtCoder().fetch_ratings(['alice'])['alice'], get

    def test_last_rated_contest_gives_rating(self):
        rating, get = self.fetch([
            {'IsRated': True, 'NewRating': 900},
            {'IsRated': True, 'NewRating': 1250},
            {'IsRated': False, 'NewRating': 1250},
        ])
        self.assertEqual(rating, RemoteRating(1250, 'atcoder-cyan'))
        self.assertEqual(get.call_args.args[0], 'https://atcoder.jp/users/alice/history/json')

    def test_no_rated_contest_is_unrated(self):
        self.assertEqual(self.fetch([])[0], UNRATED)

    def test_colour_bands(self):
        from judge.remote_judge.atcoder import rating_class
        self.assertEqual(rating_class(0), 'atcoder-gray')
        self.assertEqual(rating_class(399), 'atcoder-gray')
        self.assertEqual(rating_class(400), 'atcoder-brown')
        self.assertEqual(rating_class(2799), 'atcoder-orange')
        self.assertEqual(rating_class(2800), 'atcoder-red')
        self.assertEqual(rating_class(4000), 'atcoder-red')


class VNOJRatingTest(SimpleTestCase):
    def fetch(self, response):
        with mock.patch.object(VNOJ, 'http_get', return_value=response):
            return VNOJ().fetch_ratings(['example_user'])

    def test_current_rating_and_class(self):
        self.assertEqual(self.fetch(FakeResponse(text=VNOJ_PROFILE)),
                         {'example_user': RemoteRating(1707, 'rate-expert')})

    def test_unrated_profile(self):
        self.assertEqual(self.fetch(FakeResponse(text=VNOJ_UNRATED_PROFILE)), {'example_user': UNRATED})

    def test_unknown_user_is_left_out(self):
        self.assertEqual(self.fetch(FakeResponse(404)), {})


class RefreshRatingsTest(TestCase):
    def setUp(self):
        cache.clear()
        self.now = timezone.now()
        self.users = [create_user(username='user%d' % i) for i in range(4)]

    def account(self, user, judge='codeforces', handle=None, verified=True, checked_at=None, rating=None):
        return RemoteAccount.objects.create(
            user=user.profile, judge=judge, handle=handle or user.username + '_' + judge,
            verified_at=self.now if verified else None, rating_checked_at=checked_at, rating=rating,
        )

    def fetch_ratings(self, judge, ratings):
        return mock.patch.object(get_remote_judge(judge), 'fetch_ratings', return_value=ratings)

    def test_refreshes_due_verified_accounts_only(self):
        due = self.account(self.users[0])
        stale = self.account(self.users[1], checked_at=self.now - timedelta(days=2), rating=1000)
        fresh = self.account(self.users[2], checked_at=self.now - timedelta(hours=1), rating=1100)
        self.account(self.users[3], verified=False)

        with self.fetch_ratings('codeforces', {
            due.handle: RemoteRating(1500, 'rate-specialist'), stale.handle: UNRATED,
        }) as fetch:
            self.assertEqual(ratings_service.refresh_ratings(now=self.now), 2)

        self.assertEqual(sorted(fetch.call_args.args[0]), sorted([due.handle, stale.handle]))
        due.refresh_from_db()
        stale.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual((due.rating, due.rating_class, due.rating_checked_at), (1500, 'rate-specialist', self.now))
        self.assertEqual((stale.rating, stale.rating_class), (None, 'rate-none'))
        self.assertEqual(fresh.rating, 1100)

    def test_unread_handles_stay_due(self):
        account = self.account(self.users[0])
        with self.fetch_ratings('codeforces', {}):
            self.assertEqual(ratings_service.refresh_ratings(now=self.now), 0)
        account.refresh_from_db()
        self.assertIsNone(account.rating_checked_at)

    def test_limits_accounts_per_site_oldest_first(self):
        accounts = [self.account(user, checked_at=self.now - timedelta(days=10 - i))
                    for i, user in enumerate(self.users)]
        with self.fetch_ratings('codeforces', {}) as fetch:
            ratings_service.refresh_ratings(now=self.now, per_site=2)
        self.assertEqual(fetch.call_args.args[0], [accounts[0].handle, accounts[1].handle])

    def test_each_site_is_asked_for_its_own_handles(self):
        cf = self.account(self.users[0], judge='codeforces')
        vnoj = self.account(self.users[0], judge='vnoj')
        with self.fetch_ratings('codeforces', {}) as cf_fetch, self.fetch_ratings('vnoj', {}) as vnoj_fetch:
            ratings_service.refresh_ratings(now=self.now)
        self.assertEqual(cf_fetch.call_args.args[0], [cf.handle])
        self.assertEqual(vnoj_fetch.call_args.args[0], [vnoj.handle])

    def test_skips_while_another_refresh_runs(self):
        self.account(self.users[0])
        cache.add(ratings_service.LOCK_KEY, 1)
        with self.fetch_ratings('codeforces', {}) as fetch:
            self.assertEqual(ratings_service.refresh_ratings(now=self.now), 0)
        fetch.assert_not_called()


class ProfileLinkedAccountsTest(TestCase):
    def setUp(self):
        self.alice = create_user(username='alice')
        self.viewer = create_user(username='viewer')
        now = timezone.now()
        RemoteAccount.objects.create(user=self.alice.profile, judge='codeforces', handle='Alice_CF', verified_at=now,
                                     rating=1650, rating_class='rate-expert', rating_checked_at=now)
        RemoteAccount.objects.create(user=self.alice.profile, judge='atcoder', handle='alice_at', verified_at=now,
                                     rating_class='rate-none', rating_checked_at=now)
        RemoteAccount.objects.create(user=self.alice.profile, judge='vnoj', handle='alice_pending',
                                     verify_started_at=now, verify_code='post')

    def test_profile_lists_verified_handles_with_ratings(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('user_page', args=['alice']))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Linked accounts')
        self.assertContains(response, 'https://codeforces.com/profile/Alice_CF')
        self.assertContains(response, '<span class="remote-rating rate-expert">1650</span>', html=True)
        self.assertContains(response, 'remote_judge/codeforces.png')
        self.assertContains(response, 'https://atcoder.jp/users/alice_at')
        self.assertContains(response, 'remote_judge/atcoder.png')
        self.assertNotContains(response, 'alice_pending')

    def test_no_section_without_verified_accounts(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('user_page', args=['viewer']))
        self.assertNotContains(response, 'Linked accounts')


class VerifyQueuesRatingRefreshTest(TestCase):
    def test_verify_clears_old_rating_and_queues_refresh(self):
        cache.clear()
        alice = create_user(username='alice')
        now = timezone.now()
        account = RemoteAccount.objects.create(
            user=alice.profile, judge='codeforces', handle='alice_cf', verify_started_at=now - timedelta(minutes=1),
            verify_code='4A', rating=999, rating_class='rate-newbie', rating_checked_at=now,
        )
        result = RemoteResult(
            remote_id='1', remote_code='4A', handle='Alice_CF', submitted_at=now, state='DONE', result='CE',
            case_points=0, case_total=0, time=None, memory=None, language='', url='',
        )
        self.client.force_login(alice)
        with mock.patch.object(get_remote_judge('codeforces'), 'fetch', return_value=[result]), \
                mock.patch('judge.views.remote_judge.remote_judge_refresh_ratings') as task, \
                self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('user_remote_accounts'), {'judge': 'codeforces', 'action': 'verify'})

        account.refresh_from_db()
        self.assertIsNotNone(account.verified_at)
        self.assertEqual((account.rating, account.rating_class, account.rating_checked_at), (None, '', None))
        task.delay.assert_called_once_with()
