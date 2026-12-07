import json
import os
from datetime import datetime, timezone
from unittest import mock

import requests
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from judge.remote_judge.atcoder import AtCoder
from judge.remote_judge.base import FetchError, RemoteJudge, RemoteResult
from judge.remote_judge.codeforces import Codeforces
from judge.remote_judge.constants import DONE, JUDGING, QUEUED
from judge.remote_judge.vnoj import VNOJ

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures', 'remote_judge')
UTC = timezone.utc


def load_text(name):
    with open(os.path.join(FIXTURES, name), encoding='utf-8') as f:
        return f.read()


def load_json(name):
    return json.loads(load_text(name))


class FakeResponse:
    def __init__(self, status_code=200, text='', data=None):
        self.status_code = status_code
        self.text = text
        self._data = data

    def json(self):
        return self._data


class CodeforcesTest(SimpleTestCase):
    since = datetime.fromtimestamp(1796616000, tz=UTC)

    def fetch(self, codes, payload=None):
        judge = Codeforces()
        if payload is None:
            payload = load_json('codeforces_user_status.json')
        with mock.patch.object(Codeforces, 'http_get', return_value=FakeResponse(data=payload)) as get:
            results = judge.fetch('example_user', codes, self.since)
        return results, get

    def test_fetch_states_and_verdicts(self):
        results, get = self.fetch(['2286H'])
        by_id = {r.remote_id: r for r in results}
        self.assertEqual(set(by_id), {'401152398', '401152364', '401152330', '401152301', '401152270'})

        ac = by_id['401152398']
        self.assertEqual(ac, RemoteResult(
            remote_id='401152398',
            remote_code='2286H',
            handle='Example_User',
            submitted_at=datetime.fromtimestamp(1796616241, tz=UTC),
            state=DONE,
            result='AC',
            case_points=1.0,
            case_total=1.0,
            time=0.218,
            memory=2200.0,
            language='Kotlin 2.2',
            url='https://codeforces.com/contest/2286/submission/401152398',
        ))

        wa = by_id['401152364']
        self.assertEqual((wa.state, wa.result, wa.case_points, wa.case_total), (DONE, 'WA', 0.0, 1.0))
        self.assertEqual(wa.memory, 0.0)

        pending = by_id['401152330']
        self.assertEqual((pending.state, pending.result, pending.case_points, pending.case_total),
                         (QUEUED, None, 0.0, 0.0))
        self.assertIsNone(pending.time)
        self.assertIsNone(pending.memory)

        testing = by_id['401152301']
        self.assertEqual((testing.state, testing.result), (JUDGING, None))

        ce = by_id['401152270']
        self.assertEqual((ce.state, ce.result, ce.case_points, ce.case_total), (DONE, 'CE', 0.0, 1.0))

        params = get.call_args.kwargs['params']
        self.assertEqual(params, {'handle': 'example_user', 'from': 1, 'count': 100})
        self.assertEqual(get.call_args.args[0], 'https://codeforces.com/api/user.status')
        self.assertEqual(get.call_args.kwargs['ok_statuses'], (200,))

    def test_fetch_gym_url(self):
        results, _ = self.fetch(['100001C'])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].remote_code, '100001C')
        self.assertEqual(results[0].url, 'https://codeforces.com/gym/100001/submission/401152200')

    def test_fetch_api_error_raises(self):
        payload = {'status': 'FAILED', 'comment': 'handle: User with handle x not found'}
        with self.assertRaises(FetchError):
            self.fetch(['2286H'], payload=payload)

    def test_parse_code(self):
        judge = Codeforces()
        self.assertEqual(judge.parse_code('1234A'), '1234A')
        self.assertEqual(judge.parse_code('1234b1'), '1234B1')
        self.assertEqual(judge.parse_code('100001C'), '100001C')
        self.assertEqual(judge.parse_code('https://codeforces.com/contest/1234/problem/A'), '1234A')
        self.assertEqual(judge.parse_code('https://codeforces.com/problemset/problem/1234/A'), '1234A')
        self.assertEqual(judge.parse_code('https://codeforces.com/gym/100001/problem/C'), '100001C')
        self.assertEqual(judge.parse_code('https://mirror.codeforces.com/contest/1234/problem/b1/?lang=en'), '1234B1')
        self.assertEqual(judge.parse_code('https://www.codeforces.com/contest/1234/problem/A/'), '1234A')
        for bad in ('abc', 'https://codeforces.com/blog/entry/1', ''):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                judge.parse_code(bad)

    def test_urls(self):
        judge = Codeforces()
        self.assertEqual(judge.problem_url('1234A'), 'https://codeforces.com/contest/1234/problem/A')
        self.assertEqual(judge.submit_url('1234A'), 'https://codeforces.com/contest/1234/submit/A')
        self.assertEqual(judge.submit_url('100001C'), 'https://codeforces.com/gym/100001/submit/C')
        self.assertEqual(judge.problem_url('100001C'), 'https://codeforces.com/gym/100001/problem/C')


class AtCoderTest(SimpleTestCase):
    since = datetime.fromtimestamp(1795963000, tz=UTC)

    def fetch(self, codes):
        judge = AtCoder()
        payload = load_json('atcoder_user_submissions.json')
        with mock.patch.object(AtCoder, 'http_get', return_value=FakeResponse(data=payload)) as get:
            results = judge.fetch('example_user', codes, self.since)
        return results, get

    def test_fetch_maps_results(self):
        results, get = self.fetch(['abc300/abc300_a'])
        by_id = {r.remote_id: r for r in results}
        self.assertEqual(set(by_id), {'81191583', '81191650', '81191700', '81191900'})

        ac = by_id['81191583']
        self.assertEqual(ac, RemoteResult(
            remote_id='81191583',
            remote_code='abc300/abc300_a',
            handle='example_user',
            submitted_at=datetime.fromtimestamp(1795963489, tz=UTC),
            state=DONE,
            result='AC',
            case_points=1.0,
            case_total=1.0,
            time=0.002,
            memory=None,
            language='C++ 23 (gcc 12.2)',
            url='https://atcoder.jp/contests/abc300/submissions/81191583',
        ))
        self.assertEqual(by_id['81191650'].result, 'RTE')
        self.assertEqual(by_id['81191700'].result, 'WA')
        self.assertEqual(by_id['81191900'].result, 'CE')
        self.assertIsNone(by_id['81191900'].time)
        self.assertEqual((by_id['81191650'].case_points, by_id['81191650'].case_total), (0.0, 1.0))

        self.assertEqual(get.call_args.kwargs['params'], {'user': 'example_user', 'from_second': 1795963000})
        self.assertEqual(get.call_args.args[0], 'https://kenkoooo.com/atcoder/atcoder-api/v3/user/submissions')

    def test_match_uses_requested_code_across_contests(self):
        results, _ = self.fetch(['abc301/abc300_a'])
        self.assertTrue(results)
        for r in results:
            self.assertEqual(r.remote_code, 'abc301/abc300_a')
            self.assertTrue(r.url.startswith('https://atcoder.jp/contests/abc300/submissions/'))

    def test_other_tasks_ignored(self):
        results, _ = self.fetch(['abc300/abc300_c'])
        self.assertEqual(results, [])

    def test_parse_code(self):
        judge = AtCoder()
        self.assertEqual(judge.parse_code('abc300/abc300_a'), 'abc300/abc300_a')
        for bad in ('abc300', 'abc300_a', 'https://atcoder.jp/contests/abc300/tasks/abc300_a', 'a/b/c'):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                judge.parse_code(bad)

    def test_urls(self):
        judge = AtCoder()
        self.assertEqual(judge.problem_url('abc300/abc300_a'), 'https://atcoder.jp/contests/abc300/tasks/abc300_a')
        self.assertEqual(
            judge.submit_url('abc300/abc300_a'),
            'https://atcoder.jp/contests/abc300/submit?taskScreenName=abc300_a',
        )


class VNOJTest(SimpleTestCase):
    def fetch(self, codes, response):
        judge = VNOJ()
        with mock.patch.object(VNOJ, 'http_get', return_value=response) as get:
            results = judge.fetch('example_user', codes, datetime.fromtimestamp(0, tz=UTC))
        return results, get

    def test_fetch_parses_rows(self):
        html = load_text('vnoj_submissions.html')
        results, get = self.fetch(['post'], FakeResponse(200, text=html))
        by_id = {r.remote_id: r for r in results}
        self.assertEqual(list(by_id), ['14119246', '14119190', '14119260', '14119280', '14119150', '14119100'])

        ac = by_id['14119246']
        self.assertEqual(ac, RemoteResult(
            remote_id='14119246',
            remote_code='post',
            handle='example_user',
            submitted_at=datetime(2026, 12, 7, 8, 55, 44, 91923, tzinfo=UTC),
            state=DONE,
            result='AC',
            case_points=6.0,
            case_total=6.0,
            time=0.010136565892025828,
            memory=712.0,
            language='C++17',
            url='https://oj.vnoi.info/submission/14119246',
        ))

        wa = by_id['14119190']
        self.assertEqual((wa.state, wa.result, wa.case_points, wa.case_total), (DONE, 'WA', 3.0, 6.0))
        self.assertEqual(wa.time, 0.5)
        self.assertEqual(wa.memory, 1536.0)

        queued = by_id['14119260']
        self.assertEqual((queued.state, queued.result, queued.case_points, queued.case_total),
                         (QUEUED, None, 0.0, 0.0))
        self.assertIsNone(queued.time)
        self.assertIsNone(queued.memory)

        grading = by_id['14119280']
        self.assertEqual((grading.state, grading.result), (JUDGING, None))

        ce = by_id['14119150']
        self.assertEqual((ce.state, ce.result, ce.case_points, ce.case_total), (DONE, 'CE', 0.0, 0.0))
        self.assertIsNone(ce.time)
        self.assertIsNone(ce.memory)
        self.assertEqual(ce.submitted_at, datetime(2026, 12, 7, 8, 40, 2, 777777, tzinfo=UTC))

        pac = by_id['14119100']
        self.assertEqual((pac.result, pac.case_points, pac.case_total), ('PAC', 4.0, 6.0))
        self.assertEqual(pac.memory, 2048.0)

        self.assertEqual(get.call_args.args[0], 'https://oj.vnoi.info/problem/post/submissions/example_user/')
        self.assertEqual(get.call_args.kwargs['headers'], {'Accept-Language': 'en'})
        self.assertEqual(get.call_args.kwargs['ok_statuses'], (200, 404))

    def test_404_is_empty(self):
        results, _ = self.fetch(['post'], FakeResponse(404, text='Not found'))
        self.assertEqual(results, [])

    def test_parse_code(self):
        judge = VNOJ()
        self.assertEqual(judge.parse_code('post'), 'post')
        self.assertEqual(judge.parse_code('Hello_World1'), 'hello_world1')
        for bad in ('', 'a-b', 'https://oj.vnoi.info/problem/post'):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                judge.parse_code(bad)

    def test_urls(self):
        judge = VNOJ()
        self.assertEqual(judge.problem_url('post'), 'https://oj.vnoi.info/problem/post')
        self.assertEqual(judge.submit_url('post'), 'https://oj.vnoi.info/problem/post/submit')


class FakeSite(RemoteJudge):
    key = 'fakesite'
    name = 'Fake'
    min_interval = 2.0


class HttpGetTest(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.judge = FakeSite()

    def tearDown(self):
        cache.clear()

    def expire_site(self):
        """Simulate the passage of time: drop the slot and cooldown entries, keep the backoff level."""
        cache.delete(self.judge._slot_key)
        cache.delete(self.judge._cooldown_key)

    def test_slot_blocks_second_request_within_min_interval(self):
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse()) as get:
            self.judge.http_get('https://example.invalid/a', wait=0)
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
            self.assertEqual(get.call_count, 1)

            self.expire_site()
            self.judge.http_get('https://example.invalid/a', wait=0)
            self.assertEqual(get.call_count, 2)

    def test_busy_slot_waits_then_gives_up(self):
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse()):
            self.judge.http_get('https://example.invalid/a', wait=0)
        with mock.patch('judge.remote_judge.base.requests.get') as get, \
                mock.patch('judge.remote_judge.base.time.sleep') as sleep, \
                mock.patch('judge.remote_judge.base.time.monotonic', side_effect=[0, 0, 0.6, 1.1]):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=1.0)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(get.call_count, 0)

    def test_429_sets_cooldown_with_doubling(self):
        fake_cache = mock.Mock(wraps=cache)
        with mock.patch('judge.remote_judge.base.cache', fake_cache), \
                mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(429)):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
            self.assertTrue(cache.get(self.judge._cooldown_key))
            self.expire_site()
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)

        timeouts = [
            c.kwargs['timeout'] for c in fake_cache.set.call_args_list
            if c.args[0] == self.judge._cooldown_key
        ]
        self.assertEqual(timeouts, [30, 60])
        self.assertEqual(cache.get(self.judge._level_key), 2)

    def test_cooldown_short_circuits_without_request(self):
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(403)) as get:
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
            with self.assertRaisesMessage(FetchError, 'cooling down'):
                self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertEqual(get.call_count, 1)

    def test_success_resets_backoff_level(self):
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(429)):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertEqual(cache.get(self.judge._level_key), 1)

        self.expire_site()
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(200)):
            response = self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(cache.get(self.judge._level_key))

    def test_no_proxy_by_default(self):
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse()) as get:
            self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertIsNone(get.call_args.kwargs['proxies'])

    def test_proxy_only_for_the_configured_site(self):
        proxy = 'http://100.64.0.1:8888'
        with self.settings(REMOTE_JUDGE_PROXIES={self.judge.key: proxy, 'other': 'http://other:1'}), \
                mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse()) as get:
            self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertEqual(get.call_args.kwargs['proxies'], {'http': proxy, 'https': proxy})

        self.expire_site()
        with self.settings(REMOTE_JUDGE_PROXIES={'other': 'http://other:1'}), \
                mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse()) as get:
            self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertIsNone(get.call_args.kwargs['proxies'])

    def test_proxy_down_enters_cooldown(self):
        with self.settings(REMOTE_JUDGE_PROXIES={self.judge.key: 'http://100.64.0.1:8888'}), \
                mock.patch('judge.remote_judge.base.requests.get', side_effect=requests.exceptions.ProxyError()):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertTrue(self.judge.is_cooling_down())

    def test_timeout_enters_cooldown(self):
        with mock.patch('judge.remote_judge.base.requests.get', side_effect=requests.Timeout()):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertTrue(self.judge.is_cooling_down())

    def test_server_error_enters_cooldown(self):
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(503)):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0)
        self.assertTrue(self.judge.is_cooling_down())

    def test_unexpected_status_does_not_cooldown(self):
        # Codeforces answers 400 for an unknown handle; only the listed statuses are accepted.
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(400)):
            with self.assertRaises(FetchError):
                self.judge.http_get('https://example.invalid/a', wait=0, ok_statuses=(200,))
        self.assertFalse(self.judge.is_cooling_down())

    def test_codeforces_unknown_handle_does_not_cooldown(self):
        judge = Codeforces()
        with mock.patch('judge.remote_judge.base.requests.get', return_value=FakeResponse(400)):
            with self.assertRaises(FetchError):
                judge.fetch('nobody_here', ['1234A'], datetime.fromtimestamp(0, tz=UTC))
        self.assertFalse(judge.is_cooling_down())
