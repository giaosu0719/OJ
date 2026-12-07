from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from judge.remote_judge.base import RemoteJudge, RemoteResult
from judge.remote_judge.constants import DONE, JUDGING, QUEUED, RETRY, SEARCHING, STALE
from judge.remote_judge.machine import Abandon, Done, Match, RowSnapshot, Stale, Update, Wait, decide, \
    decide_matched

UTC = timezone.utc
CLICK = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
WINDOW = timedelta(seconds=60)   # PLAN_v1 D5
SKEW = timedelta(seconds=5)      # PLAN_v1 D5
REMOTE_CODE = '1234A'


def at(seconds):
    """Instant `seconds` after the click."""
    return CLICK + timedelta(seconds=seconds)


class FakeSite(RemoteJudge):
    """Codeforces-like site: lists pending submissions, short lag."""
    key = 'fake'
    name = 'Fake'

    def __init__(self, lists_pending=True, lag=15, search_delays=None, search_deadline=600):
        self.lists_pending = lists_pending
        self.lag = lag
        self.search_delays = list(search_delays) if search_delays is not None else [15, 30, 75]
        self.search_deadline = search_deadline


# AtCoder-like: pending submissions are not listed, so a long lag is needed before the listing is complete.
LONG_LAG_SITE = FakeSite(lists_pending=False, lag=600, search_delays=[180, 360, 600, 900], search_deadline=1800)
SITE = FakeSite()


def searching_row(attempt=0, deadline=None, remote_code=REMOTE_CODE, created_at=CLICK):
    return RowSnapshot(
        state=SEARCHING,
        created_at=created_at,
        window_start=created_at - SKEW,
        window_end=created_at + WINDOW,
        remote_code=remote_code,
        remote_id=None,
        attempt=attempt,
        deadline=deadline,
    )


def polling_row(state, attempt=0, deadline=None, remote_id='55'):
    if deadline is None:
        deadline = at(100) + (timedelta(minutes=30) if state == QUEUED else timedelta(minutes=20))
    return RowSnapshot(
        state=state,
        created_at=CLICK,
        window_start=CLICK - SKEW,
        window_end=CLICK + WINDOW,
        remote_code=REMOTE_CODE,
        remote_id=remote_id,
        attempt=attempt,
        deadline=deadline,
    )


def remote(remote_id, seconds, remote_code=REMOTE_CODE, state=QUEUED, result=None):
    return RemoteResult(
        remote_id=str(remote_id),
        remote_code=remote_code,
        handle='someone',
        submitted_at=at(seconds),
        state=state,
        result=result,
        case_points=0.0,
        case_total=0.0,
        time=None,
        memory=None,
        language='Python 3',
        url='https://example.com/submission/%s' % remote_id,
    )


class SearchingTests(SimpleTestCase):

    def test_earliest_candidate_wins(self):
        results = [remote('1', 30), remote('2', 20), remote('3', 10)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Match(results[2]))

    def test_equal_timestamps_lower_numeric_id_wins(self):
        results = [remote('10', 20), remote('100', 20), remote('9', 20)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Match(results[2]))

    def test_window_start_is_inclusive(self):
        results = [remote('1', -5)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Match(results[0]))

    def test_window_end_is_inclusive(self):
        results = [remote('1', 60)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Match(results[0]))

    def test_submission_six_seconds_before_click_is_ignored(self):
        results = [remote('1', -6)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Wait(at(30), 1))

    def test_submission_after_window_end_is_ignored(self):
        results = [remote('1', 61)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Wait(at(30), 1))

    def test_other_remote_code_is_ignored(self):
        results = [remote('1', 10, remote_code='1234B'), remote('2', 20, remote_code='1234C')]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Wait(at(30), 1))

    def test_other_remote_code_does_not_hide_matching_one(self):
        results = [remote('1', 5, remote_code='1234B'), remote('2', 20)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results), Match(results[1]))

    def test_claimed_ids_are_skipped(self):
        results = [remote('1', 5), remote('2', 6)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results, claimed_ids={'1'}), Match(results[1]))

    def test_all_candidates_claimed_waits(self):
        results = [remote('1', 5), remote('2', 6)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results, claimed_ids={'1', '2'}), Wait(at(30), 1))

    def test_unclaimed_candidate_matches_when_other_id_is_claimed(self):
        results = [remote('7', 5)]
        self.assertEqual(decide(searching_row(), SITE, at(10), results, claimed_ids={'1'}), Match(results[0]))

    def test_lists_pending_false_waits_for_lag_even_with_candidate(self):
        results = [remote('1', 10)]
        self.assertEqual(decide(searching_row(), LONG_LAG_SITE, at(100), results), Wait(at(360), 1))
        self.assertEqual(decide(searching_row(), LONG_LAG_SITE, at(659), results), Wait(at(664), 1))

    def test_lists_pending_false_matches_after_window_end_plus_lag(self):
        results = [remote('1', 10)]
        self.assertEqual(decide(searching_row(), LONG_LAG_SITE, at(660), results), Match(results[0]))

    def test_lists_pending_false_abandons_only_after_window_end_plus_lag(self):
        self.assertEqual(decide(searching_row(), LONG_LAG_SITE, at(659), []), Wait(at(664), 1))
        self.assertEqual(decide(searching_row(), LONG_LAG_SITE, at(660), []), Abandon())

    def test_abandon_only_after_window_end_plus_lag(self):
        self.assertEqual(decide(searching_row(), SITE, at(74), []), Wait(at(79), 1))
        self.assertEqual(decide(searching_row(), SITE, at(75), []), Abandon())

    def test_no_candidates_before_listing_complete_waits(self):
        self.assertEqual(decide(searching_row(), SITE, at(10), []), Wait(at(30), 1))

    def test_fetch_failed_waits_retry_and_keeps_attempt(self):
        self.assertEqual(decide(searching_row(attempt=2), SITE, at(10), None), Wait(at(10) + RETRY, 2))

    def test_fetch_failed_is_stale_at_search_deadline(self):
        self.assertEqual(decide(searching_row(), SITE, at(599), None), Wait(at(599) + RETRY, 0))
        self.assertEqual(decide(searching_row(), SITE, at(600), None), Stale('fetch_failed'))
        self.assertEqual(decide(searching_row(), SITE, at(700), None), Stale('fetch_failed'))

    def test_fetch_failed_uses_recheck_deadline_when_set(self):
        row = searching_row(deadline=at(100))
        self.assertEqual(decide(row, SITE, at(99), None), Wait(at(99) + RETRY, 0))
        self.assertEqual(decide(row, SITE, at(100), None), Stale('fetch_failed'))

    def test_recheck_deadline_overrides_created_at_plus_search_deadline(self):
        # Site deadline would be at(600); the recheck deadline is earlier and must win.
        row = searching_row(deadline=at(100))
        self.assertEqual(decide(row, SITE, at(200), None), Stale('fetch_failed'))

    def test_search_schedule_follows_search_delays_from_click(self):
        self.assertEqual(decide(searching_row(attempt=0), SITE, at(10), []), Wait(at(30), 1))
        self.assertEqual(decide(searching_row(attempt=1), SITE, at(10), []), Wait(at(75), 2))

    def test_last_search_delay_is_repeated(self):
        self.assertEqual(decide(searching_row(attempt=2), SITE, at(10), []), Wait(at(75), 3))
        self.assertEqual(decide(searching_row(attempt=3), SITE, at(10), []), Wait(at(75), 4))
        self.assertEqual(decide(searching_row(attempt=9), SITE, at(10), []), Wait(at(75), 10))

    def test_next_search_never_earlier_than_now_plus_five_seconds(self):
        self.assertEqual(decide(searching_row(attempt=0), SITE, at(28), []), Wait(at(33), 1))

    def test_search_schedule_of_long_lag_site(self):
        self.assertEqual(decide(searching_row(attempt=0), LONG_LAG_SITE, at(100), []), Wait(at(360), 1))
        self.assertEqual(decide(searching_row(attempt=2), LONG_LAG_SITE, at(100), []), Wait(at(900), 3))
        self.assertEqual(decide(searching_row(attempt=3), LONG_LAG_SITE, at(100), []), Wait(at(900), 4))
        self.assertEqual(decide(searching_row(attempt=4), LONG_LAG_SITE, at(100), []), Wait(at(900), 5))


class DecideMatchedTests(SimpleTestCase):

    def test_queued_match_enters_queued_with_reset_attempt(self):
        now = at(100)
        self.assertEqual(
            decide_matched(remote('1', 10, state=QUEUED), now),
            Update(state=QUEUED, next_check_at=at(160), attempt=0, deadline=at(100) + timedelta(minutes=30)),
        )

    def test_judging_match_enters_judging_with_reset_attempt(self):
        now = at(100)
        self.assertEqual(
            decide_matched(remote('1', 10, state=JUDGING), now),
            Update(state=JUDGING, next_check_at=at(115), attempt=0, deadline=at(100) + timedelta(minutes=20)),
        )

    def test_done_match_is_done(self):
        result = remote('1', 10, state=DONE, result='AC')
        self.assertEqual(decide_matched(result, at(100)), Done(result))


class PollingTests(SimpleTestCase):

    def test_fetch_failed_before_deadline_waits_and_keeps_attempt(self):
        row = polling_row(QUEUED, attempt=2)
        self.assertEqual(decide(row, SITE, at(200), None), Wait(at(200) + RETRY, 2))
        row = polling_row(JUDGING, attempt=3)
        self.assertEqual(decide(row, SITE, at(200), None), Wait(at(200) + RETRY, 3))

    def test_fetch_failed_past_queued_deadline_is_queue_timeout(self):
        row = polling_row(QUEUED)
        self.assertEqual(decide(row, SITE, row.deadline, None), Stale('queue_timeout'))
        self.assertEqual(decide(row, SITE, row.deadline + timedelta(seconds=1), None), Stale('queue_timeout'))

    def test_fetch_failed_past_judging_deadline_is_judging_timeout(self):
        row = polling_row(JUDGING)
        self.assertEqual(decide(row, SITE, row.deadline + timedelta(seconds=1), None), Stale('judging_timeout'))

    def test_not_listed_before_deadline_waits(self):
        row = polling_row(QUEUED, attempt=1)
        self.assertEqual(decide(row, SITE, at(200), []), Wait(at(200) + RETRY, 1))
        row = polling_row(JUDGING, attempt=1)
        self.assertEqual(decide(row, SITE, at(200), [remote('9', 10)]), Wait(at(200) + RETRY, 1))

    def test_not_listed_past_deadline_is_not_listed(self):
        for state in (QUEUED, JUDGING):
            row = polling_row(state)
            self.assertEqual(decide(row, SITE, row.deadline + timedelta(seconds=1), []), Stale('not_listed'))

    def test_done_verdict_wins_even_past_deadline(self):
        row = polling_row(QUEUED)
        found = remote('55', 10, state=DONE, result='AC')
        self.assertEqual(decide(row, SITE, row.deadline + timedelta(seconds=1), [found]), Done(found))

    def test_done_is_done_for_judging_row(self):
        row = polling_row(JUDGING, attempt=4)
        found = remote('55', 10, state=DONE, result='WA')
        self.assertEqual(decide(row, SITE, at(500), [found]), Done(found))

    def test_queued_to_judging_is_update_with_reset_attempt(self):
        row = polling_row(QUEUED, attempt=3)
        found = remote('55', 10, state=JUDGING)
        self.assertEqual(
            decide(row, SITE, at(200), [found]),
            Update(state=JUDGING, next_check_at=at(215), attempt=0, deadline=at(200) + timedelta(minutes=20)),
        )

    def test_state_change_is_update_even_past_old_deadline(self):
        row = polling_row(QUEUED)
        found = remote('55', 10, state=JUDGING)
        now = row.deadline + timedelta(seconds=1)
        self.assertEqual(
            decide(row, SITE, now, [found]),
            Update(state=JUDGING, next_check_at=now + timedelta(seconds=15), attempt=0,
                   deadline=now + timedelta(minutes=20)),
        )

    def test_match_is_by_remote_id_only(self):
        row = polling_row(QUEUED, remote_id='55')
        others = [remote('54', 10, state=DONE, result='AC'), remote('56', 10, state=JUDGING)]
        self.assertEqual(decide(row, SITE, at(200), others), Wait(at(200) + RETRY, 0))

    def test_queued_delay_sequence_repeats_last(self):
        # attempt k -> QUEUED_DELAYS[k + 1], last element repeated: 120, 240, 300, 300
        now = at(200)
        expected = [(120, 1), (240, 2), (300, 3), (300, 4), (300, 10)]
        for attempt_before, (delay, attempt_after) in zip([0, 1, 2, 3, 9], expected):
            row = polling_row(QUEUED, attempt=attempt_before)
            self.assertEqual(
                decide(row, SITE, now, [remote('55', 10, state=QUEUED)]),
                Wait(now + timedelta(seconds=delay), attempt_after),
            )

    def test_judging_delay_sequence_repeats_last(self):
        # attempt k -> JUDGING_DELAYS[k + 1]: 30, 60, 120, 240, 300, 300
        now = at(200)
        cases = [(0, 30, 1), (1, 60, 2), (2, 120, 3), (3, 240, 4), (4, 300, 5), (5, 300, 6), (20, 300, 21)]
        for attempt_before, delay, attempt_after in cases:
            row = polling_row(JUDGING, attempt=attempt_before)
            self.assertEqual(
                decide(row, SITE, now, [remote('55', 10, state=JUDGING)]),
                Wait(now + timedelta(seconds=delay), attempt_after),
            )

    def test_same_state_past_queued_deadline_is_queue_timeout(self):
        row = polling_row(QUEUED)
        found = [remote('55', 10, state=QUEUED)]
        self.assertEqual(decide(row, SITE, row.deadline + timedelta(seconds=1), found), Stale('queue_timeout'))
        self.assertIsInstance(decide(row, SITE, row.deadline - timedelta(seconds=1), found), Wait)

    def test_same_state_past_judging_deadline_is_judging_timeout(self):
        row = polling_row(JUDGING)
        found = [remote('55', 10, state=JUDGING)]
        self.assertEqual(decide(row, SITE, row.deadline + timedelta(seconds=1), found), Stale('judging_timeout'))
        self.assertIsInstance(decide(row, SITE, row.deadline - timedelta(seconds=1), found), Wait)


class TerminalStateTests(SimpleTestCase):

    def test_done_row_is_not_processed(self):
        row = polling_row(DONE)
        with self.assertRaises(ValueError):
            decide(row, SITE, at(200), [])

    def test_stale_row_is_not_processed(self):
        row = polling_row(STALE)
        with self.assertRaises(ValueError):
            decide(row, SITE, at(200), [])
