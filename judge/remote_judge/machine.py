"""Pure state machine for remote submissions (PLAN_v1 §6). No database, no HTTP."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import AbstractSet, List, Optional, Union

from judge.remote_judge.base import RemoteJudge, RemoteResult
from judge.remote_judge.constants import DONE, FETCH_FAILED, JUDGING, JUDGING_DEADLINE, JUDGING_DELAYS, \
    JUDGING_TIMEOUT, NOT_LISTED, QUEUED, QUEUED_DEADLINE, QUEUED_DELAYS, QUEUE_TIMEOUT, RETRY, SEARCHING

MIN_SEARCH_GAP = timedelta(seconds=5)


@dataclass(frozen=True)
class RowSnapshot:
    state: str
    created_at: datetime            # Submission.date, i.e. the click time
    window_start: datetime
    window_end: datetime
    remote_code: str
    remote_id: Optional[str]
    attempt: int
    deadline: Optional[datetime]    # set for QUEUED/JUDGING; for SEARCHING only after an admin recheck


@dataclass(frozen=True)
class Wait:
    next_check_at: datetime
    attempt: int


@dataclass(frozen=True)
class Match:
    result: RemoteResult


@dataclass(frozen=True)
class Update:
    state: str
    next_check_at: datetime
    attempt: int
    deadline: datetime


@dataclass(frozen=True)
class Done:
    result: RemoteResult


@dataclass(frozen=True)
class Abandon:
    pass


@dataclass(frozen=True)
class Stale:
    reason: str


Decision = Union[Wait, Match, Update, Done, Abandon, Stale]


def delay_at(delays, index):
    """`delays[index]`, repeating the last element once the list is exhausted."""
    return delays[min(index, len(delays) - 1)]


def polling_schedule(state):
    if state == QUEUED:
        return QUEUED_DELAYS, QUEUED_DEADLINE, QUEUE_TIMEOUT
    if state == JUDGING:
        return JUDGING_DELAYS, JUDGING_DEADLINE, JUDGING_TIMEOUT
    raise ValueError('no polling schedule for state %r' % state)


def search_deadline(row: RowSnapshot, site: RemoteJudge) -> datetime:
    if row.deadline is not None:
        return row.deadline
    return row.created_at + timedelta(seconds=site.search_deadline)


def next_search(row: RowSnapshot, site: RemoteJudge, now: datetime) -> Wait:
    attempt = row.attempt + 1
    when = row.created_at + timedelta(seconds=delay_at(site.search_delays, attempt))
    return Wait(next_check_at=max(when, now + MIN_SEARCH_GAP), attempt=attempt)


def enter_state(result: RemoteResult, now: datetime) -> Decision:
    """Decision for a freshly matched or changed remote submission."""
    if result.state == DONE:
        return Done(result)
    delays, deadline, _ = polling_schedule(result.state)
    return Update(state=result.state, next_check_at=now + timedelta(seconds=delays[0]), attempt=0,
                  deadline=now + deadline)


def decide_matched(result: RemoteResult, now: datetime) -> Decision:
    """Applied by the service right after a Match, in the same transaction."""
    return enter_state(result, now)


def _decide_searching(row, site, now, results, claimed_ids):
    if results is None:
        if now >= search_deadline(row, site):
            return Stale(FETCH_FAILED)
        return Wait(next_check_at=now + RETRY, attempt=row.attempt)

    candidates = [
        r for r in results
        if r.remote_code == row.remote_code and row.window_start <= r.submitted_at <= row.window_end and
        r.remote_id not in claimed_ids
    ]
    candidates.sort(key=lambda r: (r.submitted_at, int(r.remote_id) if r.remote_id.isdigit() else 0, r.remote_id))

    listing_complete = now >= row.window_end + timedelta(seconds=site.lag)
    if not site.lists_pending and not listing_complete:
        # An earlier submission may still be judging and therefore not listed yet.
        return next_search(row, site, now)
    if candidates:
        return Match(candidates[0])
    if listing_complete:
        return Abandon()
    return next_search(row, site, now)


def _decide_polling(row, now, results):
    delays, _, timeout_reason = polling_schedule(row.state)
    past_deadline = row.deadline is not None and now >= row.deadline

    if results is None:
        if past_deadline:
            return Stale(timeout_reason)
        return Wait(next_check_at=now + RETRY, attempt=row.attempt)

    found = next((r for r in results if r.remote_id == row.remote_id), None)
    if found is None:
        if past_deadline:
            return Stale(NOT_LISTED)
        return Wait(next_check_at=now + RETRY, attempt=row.attempt)

    if found.state == DONE:
        return Done(found)
    if found.state != row.state:
        return enter_state(found, now)
    if past_deadline:
        return Stale(timeout_reason)
    attempt = row.attempt + 1
    return Wait(next_check_at=now + timedelta(seconds=delay_at(delays, attempt)), attempt=attempt)


def decide(row: RowSnapshot, site: RemoteJudge, now: datetime, results: Optional[List[RemoteResult]],
           claimed_ids: AbstractSet[str] = frozenset()) -> Decision:
    """Next step for a due row. `results=None` means the fetch failed.

    `claimed_ids` are remote ids already claimed by *other* rows on the same site.
    """
    if row.state == SEARCHING:
        return _decide_searching(row, site, now, results, claimed_ids)
    if row.state in (QUEUED, JUDGING):
        return _decide_polling(row, now, results)
    raise ValueError('row in state %r is not processed' % row.state)
