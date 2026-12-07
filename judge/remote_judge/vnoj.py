import re
from datetime import datetime, timezone
from urllib.parse import quote

import lxml.html
from django.core.exceptions import ValidationError

from judge.ratings import RATING_CLASS
from judge.remote_judge.base import FetchError, RemoteJudge, RemoteRating, RemoteResult, UNRATED
from judge.remote_judge.constants import DONE, JUDGING, QUEUED, RESULT_CODES

CODE_RE = re.compile(r'[a-z0-9_]+')
SCORE_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)')
TIME_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*s')
MEMORY_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*(KB|MB|GB)')
MEMORY_UNITS = {'KB': 1, 'MB': 1024, 'GB': 1024 * 1024}


def _cls(name):
    return "contains(concat(' ', normalize-space(@class), ' '), ' %s ')" % name


ROWS = '//div[%s]' % _cls('submission-row')
STATUS = './/*[%s]//*[%s]' % (_cls('state'), _cls('status'))
LANGUAGE = './/*[%s]//*[%s]' % (_cls('state'), _cls('language'))
SCORE = './/*[%s]' % _cls('score')
HANDLE = './/*[%s]//a[starts-with(@href, "/user/")]' % _cls('sub-info')
ISO_TIME = './/*[%s]//*[%s]//span[@data-iso]/@data-iso' % (_cls('sub-main'), _cls('time'))
USAGE_TIME = './/*[%s]//*[%s]/@title' % (_cls('sub-usage'), _cls('time'))
USAGE_MEMORY = './/*[%s]//*[%s]' % (_cls('sub-usage'), _cls('memory'))
# Profile sidebar: Rating, Min. rating, Max rating, each a rate-group; the first is the current rating.
RATING = '//span[%s]/span[%s]' % (_cls('rate-group'), _cls('rating'))
RATING_CLASSES = frozenset(RATING_CLASS)


def _text(node, expr):
    found = node.xpath(expr)
    return found[0].text_content().strip() if found else ''


def _float(text):
    return float(text.replace(',', '.'))


class VNOJ(RemoteJudge):
    key = 'vnoj'
    name = 'VNOJ'
    min_interval = 2.0
    lists_pending = True
    lag = 15
    search_delays = [15, 30, 75]
    search_deadline = 600
    verify_codes = ['post']

    def parse_code(self, code):
        code = code.strip().lower()
        if not CODE_RE.fullmatch(code):
            raise ValidationError('Enter a VNOJ problem code such as post.')
        return code

    def problem_url(self, code):
        return 'https://oj.vnoi.info/problem/%s' % code

    def submit_url(self, code):
        return 'https://oj.vnoi.info/problem/%s/submit' % code

    def profile_url(self, handle):
        return 'https://oj.vnoi.info/user/%s' % quote(handle)

    def fetch_rating(self, handle, wait=2.0):
        response = self.http_get(
            self.profile_url(handle), headers={'Accept-Language': 'en'}, wait=wait, ok_statuses=(200, 404),
        )
        if response.status_code == 404:
            raise FetchError('vnoj: no user %s' % handle)
        return self._parse_rating(response.text)

    def _parse_rating(self, text):
        doc = lxml.html.fromstring(text)
        if not doc.xpath('//*[%s]' % _cls('user-sidebar')):
            raise FetchError('vnoj: not a profile page')
        found = doc.xpath(RATING)
        if not found:
            return UNRATED
        node = found[0]
        css_class = next((name for name in node.get('class', '').split() if name in RATING_CLASSES), 'rate-none')
        return RemoteRating(int(node.text_content().strip()), css_class)

    def fetch(self, handle, codes, since, wait=2.0):
        results = []
        for code in codes:
            response = self.http_get(
                'https://oj.vnoi.info/problem/%s/submissions/%s/' % (code, handle),
                headers={'Accept-Language': 'en'},
                wait=wait,
                ok_statuses=(200, 404),
            )
            if response.status_code == 404:
                continue
            results.extend(self._parse_page(response.text, code))
        return results

    def _parse_page(self, text, code):
        doc = lxml.html.fromstring(text)
        # Present even when the list is empty; a page without it (maintenance, challenge) must not read as "none".
        if not doc.xpath('//*[@id="submissions-table"]'):
            raise FetchError('vnoj: no submissions table on the page')
        results = []
        for row in doc.xpath(ROWS):
            result = self._parse_row(row, code)
            if result is not None:
                results.append(result)
        return results

    def _parse_row(self, row, code):
        remote_id = row.get('id')
        iso = row.xpath(ISO_TIME)
        if not remote_id or not iso:
            return None
        submitted_at = datetime.fromisoformat(iso[0])
        if submitted_at.tzinfo is None:
            submitted_at = submitted_at.replace(tzinfo=timezone.utc)

        status = _text(row, STATUS)
        if status in ('QU', 'P'):
            state, result = QUEUED, None
        elif status == 'G':
            state, result = JUDGING, None
        else:
            state = DONE
            result = status if status in RESULT_CODES else 'IE'

        case_points = case_total = 0.0
        score = SCORE_RE.search(_text(row, SCORE))
        if state == DONE and score:
            case_points = _float(score.group(1))
            case_total = _float(score.group(2))

        time = None
        usage_time = TIME_RE.fullmatch(''.join(row.xpath(USAGE_TIME)).strip())
        if usage_time:
            time = _float(usage_time.group(1))

        memory = None
        usage_memory = MEMORY_RE.fullmatch(_text(row, USAGE_MEMORY))
        if usage_memory:
            memory = _float(usage_memory.group(1)) * MEMORY_UNITS[usage_memory.group(2)]

        return RemoteResult(
            remote_id=remote_id,
            remote_code=code,
            handle=_text(row, HANDLE),
            submitted_at=submitted_at.astimezone(timezone.utc),
            state=state,
            result=result,
            case_points=case_points,
            case_total=case_total,
            time=time,
            memory=memory,
            language=_text(row, LANGUAGE),
            url='https://oj.vnoi.info/submission/%s' % remote_id,
        )
