import re
from bisect import bisect
from datetime import datetime, timezone
from urllib.parse import quote

from django.core.exceptions import ValidationError

from judge.remote_judge.base import FetchError, RemoteJudge, RemoteRating, RemoteResult, UNRATED
from judge.remote_judge.constants import DONE

CODE_RE = re.compile(r'([a-z0-9_-]+)/([a-z0-9_-]+)')

RESULTS = {
    'AC': 'AC',
    'WA': 'WA',
    'TLE': 'TLE',
    'MLE': 'MLE',
    'RE': 'RTE',
    'CE': 'CE',
    'OLE': 'OLE',
    'QLE': 'WA',
}

# AtCoder's rating colours: below 400 gray, then brown, green, ... from 2800 red.
COLOR_BOUNDS = [400, 800, 1200, 1600, 2000, 2400, 2800]
COLORS = ['gray', 'brown', 'green', 'cyan', 'blue', 'yellow', 'orange', 'red']


def rating_class(rating):
    return 'atcoder-%s' % COLORS[bisect(COLOR_BOUNDS, rating)]


class AtCoder(RemoteJudge):
    key = 'atcoder'
    name = 'AtCoder'
    min_interval = 2.0
    lists_pending = False
    lag = 600
    search_delays = [180, 360, 600, 900]
    search_deadline = 1800
    verify_codes = ['abc086/abc086_a', 'abc081/abc081_a', 'abc087/abc087_b', 'abc083/abc083_b', 'abc088/abc088_b']

    def parse_code(self, code):
        code = code.strip().lower()
        if not CODE_RE.fullmatch(code):
            raise ValidationError('Enter an AtCoder task such as abc300/abc300_a.')
        return code

    def problem_url(self, code):
        contest, task = code.split('/')
        return 'https://atcoder.jp/contests/%s/tasks/%s' % (contest, task)

    def submit_url(self, code):
        contest, task = code.split('/')
        return 'https://atcoder.jp/contests/%s/submit?taskScreenName=%s' % (contest, task)

    def profile_url(self, handle):
        return 'https://atcoder.jp/users/%s' % quote(handle)

    def fetch_rating(self, handle, wait=2.0):
        # Public contest history, oldest first; an unknown user gets an empty list.
        response = self.http_get(
            'https://atcoder.jp/users/%s/history/json' % quote(handle), wait=wait, ok_statuses=(200,),
        )
        history = response.json()
        if not isinstance(history, list):
            raise FetchError('atcoder: unexpected history %r' % (history,))
        rated = [item for item in history if item.get('IsRated')]
        if not rated:
            return UNRATED
        rating = int(rated[-1]['NewRating'])
        return RemoteRating(rating, rating_class(rating))

    def fetch(self, handle, codes, since, wait=2.0):
        by_task = {}
        for code in codes:
            by_task.setdefault(code.split('/')[1], []).append(code)

        response = self.http_get(
            'https://kenkoooo.com/atcoder/atcoder-api/v3/user/submissions',
            params={'user': handle, 'from_second': int(since.timestamp())},
            wait=wait,
            ok_statuses=(200,),
        )
        items = response.json()
        if not isinstance(items, list):
            raise FetchError('atcoder: unexpected response %r' % (items,))
        results = []
        for item in items:
            for code in by_task.get(item['problem_id'], []):
                results.append(self._result(item, code))
        return results

    def _result(self, item, code):
        result = RESULTS.get(item['result'], 'IE')
        execution_time = item.get('execution_time')
        return RemoteResult(
            remote_id=str(item['id']),
            remote_code=code,
            handle=item['user_id'],
            submitted_at=datetime.fromtimestamp(item['epoch_second'], tz=timezone.utc),
            state=DONE,
            result=result,
            case_points=1.0 if result == 'AC' else 0.0,
            case_total=1.0,
            time=execution_time / 1000 if execution_time is not None else None,
            memory=None,
            language=item['language'],
            url='https://atcoder.jp/contests/%s/submissions/%d' % (item['contest_id'], item['id']),
        )
