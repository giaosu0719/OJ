import re
from datetime import datetime, timezone

from django.core.exceptions import ValidationError

from judge.remote_judge.base import FetchError, RemoteJudge, RemoteResult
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
