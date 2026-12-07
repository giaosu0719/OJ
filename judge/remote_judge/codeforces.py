import re
from datetime import datetime, timezone
from urllib.parse import quote

from django.core.exceptions import ValidationError

from judge.remote_judge.base import FetchError, RemoteJudge, RemoteRating, RemoteResult, UNRATED
from judge.remote_judge.constants import DONE, JUDGING, QUEUED

CODE_RE = re.compile(r'(\d+)([A-Z][0-9]?)')
URL_RE = re.compile(
    r'https?://(?:www\.|mirror\.)?codeforces\.com/'
    r'(?:(?:contest|gym)/(?P<cid>\d+)/problem|problemset/problem/(?P<pcid>\d+))'
    r'/(?P<index>[A-Z][0-9]?)/?(?:[?#]\S*)?',
    re.IGNORECASE,
)

VERDICTS = {
    'OK': 'AC',
    'WRONG_ANSWER': 'WA',
    'PRESENTATION_ERROR': 'WA',
    'CHALLENGED': 'WA',
    'TIME_LIMIT_EXCEEDED': 'TLE',
    'IDLENESS_LIMIT_EXCEEDED': 'TLE',
    'MEMORY_LIMIT_EXCEEDED': 'MLE',
    'RUNTIME_ERROR': 'RTE',
    'SECURITY_VIOLATED': 'RTE',
    'COMPILATION_ERROR': 'CE',
    'PARTIAL': 'PAC',
    'SKIPPED': 'AB',
}

# Codeforces ranks; our rate-* classes use the same names.
RANKS = frozenset((
    'newbie', 'pupil', 'specialist', 'expert', 'candidate master', 'master', 'international master',
    'grandmaster', 'international grandmaster', 'legendary grandmaster',
))
RATINGS_BATCH = 100
NOT_FOUND_RE = re.compile(r'User with handle (\S+) not found')


def _split(code):
    m = CODE_RE.fullmatch(code)
    return int(m.group(1)), m.group(2)


def _section(contest_id):
    return 'gym' if contest_id >= 100000 else 'contest'


class Codeforces(RemoteJudge):
    key = 'codeforces'
    name = 'Codeforces'
    min_interval = 2.0
    lists_pending = True
    lag = 15
    search_delays = [15, 30, 75]
    search_deadline = 600
    verify_codes = ['4A', '1A', '71A', '158A', '231A', '282A', '263A', '50A']

    def parse_code(self, code):
        code = code.strip()
        m = URL_RE.fullmatch(code)
        if m:
            code = (m.group('cid') or m.group('pcid')) + m.group('index')
        m = CODE_RE.fullmatch(code.upper())
        if not m:
            raise ValidationError('Enter a Codeforces problem such as 1234A or a problem URL.')
        return '%d%s' % (int(m.group(1)), m.group(2))

    def problem_url(self, code):
        contest_id, index = _split(code)
        return 'https://codeforces.com/%s/%d/problem/%s' % (_section(contest_id), contest_id, index)

    def submit_url(self, code):
        contest_id, index = _split(code)
        return 'https://codeforces.com/%s/%d/submit/%s' % (_section(contest_id), contest_id, index)

    def profile_url(self, handle):
        return 'https://codeforces.com/profile/%s' % quote(handle)

    def fetch_rating(self, handle, wait=2.0):
        ratings = self.fetch_ratings([handle], wait=wait)
        if handle not in ratings:
            raise FetchError('codeforces: rating of %s not read' % handle)
        return ratings[handle]

    def fetch_ratings(self, handles, wait=2.0, deadline=None):
        """One user.info call per batch. A handle that no longer exists fails the whole call and is named in the
        error, so it is dropped and the call repeated."""
        handles = list(handles)
        ratings = {}
        for start in range(0, len(handles), RATINGS_BATCH):
            batch = handles[start:start + RATINGS_BATCH]
            while batch:
                if self.is_cooling_down():
                    return ratings
                try:
                    ratings.update(self.guarded(self._fetch_ratings, batch, wait))
                    break
                except FetchError as e:
                    missing = NOT_FOUND_RE.search(str(e))
                    remaining = [handle for handle in batch
                                 if not missing or handle.lower() != missing.group(1).lower()]
                    if len(remaining) == len(batch):
                        return ratings
                    batch = remaining
        return ratings

    def _fetch_ratings(self, handles, wait):
        response = self.http_get(
            'https://codeforces.com/api/user.info',
            params={'handles': ';'.join(handles)},
            wait=wait,
            ok_statuses=(200, 400),
        )
        data = response.json()
        if data.get('status') != 'OK':
            raise FetchError('codeforces: %s' % data.get('comment', 'unknown error'))
        users = {user['handle'].lower(): user for user in data['result']}
        ratings = {}
        for handle in handles:
            user = users.get(handle.lower())
            if user is None:
                continue
            if user.get('rating') is None:
                ratings[handle] = UNRATED
            else:
                rank = user.get('rank', '')
                ratings[handle] = RemoteRating(
                    int(user['rating']), 'rate-' + rank.replace(' ', '-') if rank in RANKS else 'rate-none',
                )
        return ratings

    def fetch(self, handle, codes, since, wait=2.0):
        wanted = {_split(code) for code in codes}
        response = self.http_get(
            'https://codeforces.com/api/user.status',
            params={'handle': handle, 'from': 1, 'count': 100},
            wait=wait,
            ok_statuses=(200,),
        )
        data = response.json()
        if data.get('status') != 'OK':
            raise FetchError('codeforces: %s' % data.get('comment', 'unknown error'))

        since_ts = since.timestamp()
        results = []
        for item in data['result']:
            problem = item['problem']
            if (problem['contestId'], problem['index']) not in wanted:
                continue
            if item['creationTimeSeconds'] < since_ts:
                continue
            results.append(self._result(item, handle))
        return results

    def _result(self, item, handle):
        problem = item['problem']
        contest_id = problem['contestId']
        index = problem['index']
        members = item.get('author', {}).get('members', [])
        canonical = next((m['handle'] for m in members if m['handle'].lower() == handle.lower()), handle)

        verdict = item.get('verdict')
        if verdict is None:
            state = QUEUED
        elif verdict == 'TESTING':
            state = JUDGING
        else:
            state = DONE
        done = state == DONE

        result = VERDICTS.get(verdict, 'IE') if done else None
        millis = item.get('timeConsumedMillis') if done else None
        memory = item.get('memoryConsumedBytes') if done else None
        return RemoteResult(
            remote_id=str(item['id']),
            remote_code='%d%s' % (contest_id, index),
            handle=canonical,
            submitted_at=datetime.fromtimestamp(item['creationTimeSeconds'], tz=timezone.utc),
            state=state,
            result=result,
            case_points=1.0 if result == 'AC' else 0.0,
            case_total=1.0 if done else 0.0,
            time=millis / 1000 if millis is not None else None,
            memory=memory / 1024 if memory is not None else None,
            language=item.get('programmingLanguage', ''),
            url='https://codeforces.com/%s/%d/submission/%d' % (_section(contest_id), contest_id, item['id']),
        )
