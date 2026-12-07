import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('judge.remote_judge')

USER_AGENT = 'mkoj-remote-judge/1.0'
COOLDOWN_BASE = 30
COOLDOWN_MAX = 600


@dataclass(frozen=True)
class RemoteResult:
    remote_id: str
    remote_code: str            # normalised exactly like Problem.remote_code for this site
    handle: str                 # canonical spelling returned by the site
    submitted_at: datetime      # aware, UTC
    state: str                  # QUEUED | JUDGING | DONE (judge.remote_judge.constants)
    result: Optional[str]       # our result code when DONE, else None
    case_points: float
    case_total: float
    time: Optional[float]       # seconds
    memory: Optional[float]     # KB
    language: str
    url: str


@dataclass(frozen=True)
class RemoteRating:
    rating: Optional[int]       # None when the handle is unrated
    css_class: str              # colour class used on our pages, e.g. rate-expert


UNRATED = RemoteRating(None, 'rate-none')


class FetchError(Exception):
    pass


class RemoteJudge:
    """One subclass per remote site. Subclasses only make HTTP requests through `http_get`."""

    key = ''
    name = ''
    min_interval = 2.0
    lists_pending = True
    lag = 15
    search_delays = [15, 30, 75]
    search_deadline = 600
    verify_codes = []

    # Statuses that put the whole site into cooldown.
    cooldown_statuses = frozenset((403, 429))

    def parse_code(self, code: str) -> str:
        """Validate and normalise an admin-entered remote code. Raise django ValidationError if invalid."""
        raise NotImplementedError

    def problem_url(self, code: str) -> str:
        raise NotImplementedError

    def submit_url(self, code: str) -> str:
        raise NotImplementedError

    def fetch(self, handle: str, codes: Iterable[str], since: datetime, wait: float = 2.0) -> List[RemoteResult]:
        """Submissions of `handle` on any of `codes` made at or after `since` that the source returns.

        May return extra items; callers filter. Raises FetchError.
        """
        raise NotImplementedError

    def profile_url(self, handle: str) -> str:
        raise NotImplementedError

    def fetch_rating(self, handle: str, wait: float = 2.0) -> RemoteRating:
        """Current rating of `handle`. Raises FetchError (or ValueError on a page it cannot read)."""
        raise NotImplementedError

    def fetch_ratings(self, handles: Iterable[str], wait: float = 2.0,
                      deadline: Optional[float] = None) -> Dict[str, RemoteRating]:
        """Current ratings keyed by the handles as given. Handles that could not be read are left out.

        Stops early once `time.monotonic()` passes `deadline`, or when the site is cooling down.
        """
        ratings = {}
        for handle in handles:
            if (deadline is not None and time.monotonic() >= deadline) or self.is_cooling_down():
                break
            try:
                ratings[handle] = self.guarded(self.fetch_rating, handle, wait=wait)
            except FetchError:
                logger.info('%s: rating of %s not read', self.key, handle, exc_info=True)
        return ratings

    def fetch_checked(self, handle: str, codes: Iterable[str], since: datetime,
                      wait: float = 2.0) -> List[RemoteResult]:
        """`fetch`, with any response we cannot read turned into a FetchError (see `guarded`)."""
        return self.guarded(self.fetch, handle, codes, since=since, wait=wait)

    def guarded(self, func, *args, **kwargs):
        """Call a reader of this site. A response it cannot read (a changed page or API, an error page sent with
        status 200) is logged, puts the site into cooldown like an HTTP error, and is raised as FetchError, so
        callers treat it as an unreachable site instead of as \"no submissions\"."""
        try:
            return func(*args, **kwargs)
        except FetchError:
            raise
        except Exception as e:
            logger.exception('%s: unreadable response', self.key)
            self.enter_cooldown('unreadable response: %r' % e)
            raise FetchError('%s: unreadable response: %r' % (self.key, e)) from e

    # --- HTTP with per-site throttling and cooldown -------------------------------------------------

    @property
    def _cooldown_key(self):
        return 'remote_judge:cooldown:%s' % self.key

    @property
    def _level_key(self):
        return 'remote_judge:cooldown_level:%s' % self.key

    @property
    def _slot_key(self):
        return 'remote_judge:slot:%s' % self.key

    def is_cooling_down(self):
        return bool(cache.get(self._cooldown_key))

    def enter_cooldown(self, reason):
        level = cache.get(self._level_key, 0)
        duration = min(COOLDOWN_BASE * 2 ** level, COOLDOWN_MAX)
        cache.set(self._cooldown_key, 1, timeout=duration)
        cache.set(self._level_key, level + 1, timeout=3600)
        logger.warning('%s: cooling down for %ds (%s)', self.key, duration, reason)

    def acquire_slot(self, wait):
        deadline = time.monotonic() + wait
        # Cache expiry has one-second granularity (memcached may expire a key up to a second early), so hold the slot
        # one second longer than the interval to never exceed the site's rate limit.
        timeout = math.ceil(self.min_interval) + 1
        while True:
            if cache.add(self._slot_key, 1, timeout=timeout):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.25)

    def http_get(self, url, params=None, headers=None, wait=2.0, ok_statuses=(200,)):
        """GET `url` respecting the site's request budget. Returns the response if its status is in `ok_statuses`.

        Raises FetchError on cooldown, busy slot, network errors and unexpected statuses. Network errors, timeouts,
        403, 429 and 5xx put the whole site into exponential cooldown.
        """
        if self.is_cooling_down():
            raise FetchError('%s is cooling down' % self.key)
        if not self.acquire_slot(wait):
            raise FetchError('%s request budget is busy' % self.key)

        all_headers = {'User-Agent': USER_AGENT}
        if headers:
            all_headers.update(headers)
        # Optional per-site proxy (settings.REMOTE_JUDGE_PROXIES), e.g. when a site blocks the server's own address.
        proxy = getattr(settings, 'REMOTE_JUDGE_PROXIES', {}).get(self.key)
        proxies = {'http': proxy, 'https': proxy} if proxy else None
        try:
            response = requests.get(url, params=params, headers=all_headers, timeout=(5, 15), proxies=proxies)
        except requests.RequestException as e:
            self.enter_cooldown(repr(e))
            raise FetchError('%s request failed: %r' % (self.key, e))

        if response.status_code in self.cooldown_statuses or response.status_code >= 500:
            self.enter_cooldown('HTTP %d' % response.status_code)
            raise FetchError('%s returned HTTP %d' % (self.key, response.status_code))

        cache.delete(self._level_key)
        if response.status_code not in ok_statuses:
            raise FetchError('%s returned HTTP %d' % (self.key, response.status_code))
        return response
