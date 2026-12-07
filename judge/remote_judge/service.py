import logging
import time
from collections import Counter, OrderedDict
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from judge import event_poster as event
from judge import judgeapi
from judge.models import ContestSubmission, Submission, SubmissionSource
from judge.models.remote_judge import RemoteAccount, RemoteSubmission
from judge.remote_judge import get_remote_language, machine, registry
from judge.remote_judge.base import FetchError
from judge.remote_judge.constants import DONE, JUDGING, JUDGING_DEADLINE, PENDING_STATES, RETRY, SEARCHING, SKEW, \
    STALE, STALE_REASON_CHOICES, WINDOW
from judge.utils.grading import finalize_graded_submission

logger = logging.getLogger('judge.remote_judge')

TICK_LOCK_KEY = 'remote_judge:tick'
# Longer than the worst tick (time budget plus one slow request), so two ticks never overlap.
TICK_LOCK_TIMEOUT = 120
TICK_BATCH = 200
FETCH_WAIT = 2
# Fetches look this far before the earliest window of a group, so a submission made just before the click is seen.
FETCH_SLACK = timedelta(seconds=60)


def create_click(profile, problem, contest_problem=None, participation=None):
    """Record a click on a remote problem. The caller has checked permissions and runs this in a transaction."""
    account = RemoteAccount.objects.get(user=profile, judge=problem.remote_judge)
    site = registry.get_remote_judge(problem.remote_judge)

    submission = Submission(user=profile, problem=problem, language=get_remote_language(), status='QU')
    if contest_problem is not None:
        submission.contest_object = participation.contest
        if participation.live:
            submission.locked_after = participation.contest.locked_after
    submission.save()

    if contest_problem is not None:
        ContestSubmission(submission=submission, problem=contest_problem, participation=participation).save()
    SubmissionSource(submission=submission, source='').save()

    date = submission.date
    RemoteSubmission.objects.create(
        submission=submission,
        judge=problem.remote_judge,
        handle=account.handle,
        remote_code=problem.remote_code,
        state=SEARCHING,
        window_start=date - SKEW,
        window_end=date + WINDOW,
        attempt=0,
        next_check_at=date + timedelta(seconds=site.search_delays[0]),
        deadline=None,
    )

    on_commit(lambda: judgeapi._post_update_submission(submission))
    return submission


def on_commit(func):
    """Run `func` after the current transaction commits. Errors (e.g. the event daemon being down) are logged and do
    not fail the caller: the database work they follow is already committed."""
    transaction.on_commit(func, robust=True)


def tick(now=None, time_budget=8.0):
    """Process every due RemoteSubmission. Called every few seconds by Celery beat."""
    if not cache.add(TICK_LOCK_KEY, 1, timeout=TICK_LOCK_TIMEOUT):
        return
    try:
        _run_tick(now if now is not None else timezone.now(), time_budget)
    finally:
        cache.delete(TICK_LOCK_KEY)


def _run_tick(now, time_budget):
    started = time.monotonic()
    # Rows of paused sites wait untouched; once resumed they are handled as usual (late, but correctly).
    rows = RemoteSubmission.objects.filter(next_check_at__lte=now).exclude(judge__in=registry.paused_judges()) \
        .select_related('submission__problem').order_by('next_check_at')[:TICK_BATCH]

    groups = OrderedDict()
    for row in rows:
        groups.setdefault((row.judge, row.handle.lower()), []).append(row)

    for (judge_key, _handle_key), group in groups.items():
        if time.monotonic() - started >= time_budget:
            break
        _process_group(judge_key, group, now)


def _process_group(judge_key, group, now):
    site = registry.get_remote_judge(judge_key)
    group.sort(key=lambda row: row.window_start)
    # Grouping is case-insensitive, but some sites (VNOJ) look handles up case-sensitively: use the stored spelling.
    handle = group[0].handle
    since = group[0].window_start - FETCH_SLACK
    codes = {row.remote_code for row in group}

    try:
        results = site.fetch_checked(handle, codes, since, wait=FETCH_WAIT)
    except FetchError:
        logger.warning('%s: fetch for %s failed', judge_key, handle, exc_info=True)
        results = None

    fetched_ids = {r.remote_id for r in results} if results is not None else set()
    claimed = set()
    if fetched_ids:
        claimed = set(RemoteSubmission.objects.filter(judge=judge_key, remote_id__in=fetched_ids)
                      .values_list('remote_id', flat=True))

    outcomes = Counter()
    for row in group:
        try:
            outcome, matched_id = _process_row(row.pk, site, now, results, claimed)
        except IntegrityError:
            # Another row claimed this remote id in the meantime: treat as not found for this tick.
            RemoteSubmission.objects.filter(pk=row.pk).update(next_check_at=now + RETRY)
            outcome, matched_id = 'conflict', None
        except Exception:
            # A bug must not stop the other rows, nor make this row due again on every tick.
            logger.exception('%s: processing row %s failed', judge_key, row.pk)
            RemoteSubmission.objects.filter(pk=row.pk).update(next_check_at=now + RETRY)
            outcome, matched_id = 'error', None
        if matched_id is not None:
            claimed.add(matched_id)
        outcomes[outcome] += 1

    logger.info('%s: handle %s, %d rows, %s', judge_key, handle, len(group),
                ', '.join('%s=%d' % item for item in sorted(outcomes.items())))


def _process_row(pk, site, now, results, claimed):
    with transaction.atomic():
        row = RemoteSubmission.objects.select_for_update().select_related('submission__problem').get(pk=pk)
        if row.state not in PENDING_STATES or row.next_check_at is None or row.next_check_at > now:
            return 'skipped', None

        snapshot = machine.RowSnapshot(
            state=row.state,
            created_at=row.submission.date,
            window_start=row.window_start,
            window_end=row.window_end,
            remote_code=row.remote_code,
            remote_id=row.remote_id,
            attempt=row.attempt,
            deadline=row.deadline,
        )
        decision = machine.decide(snapshot, site, now, results, claimed)
        return _apply(row, decision, now)


def _apply(row, decision, now):
    """Apply a decision to a locked row. Returns (outcome name, matched remote id or None)."""
    if isinstance(decision, machine.Wait):
        row.next_check_at = decision.next_check_at
        row.attempt = decision.attempt
        row.save(update_fields=['next_check_at', 'attempt'])
        return 'wait', None

    if isinstance(decision, machine.Match):
        result = decision.result
        row.remote_id = result.remote_id
        row.remote_url = result.url
        row.remote_language = result.language
        row.save(update_fields=['remote_id', 'remote_url', 'remote_language'])
        SubmissionSource.objects.filter(submission=row.submission).update(source=result.url)
        _apply(row, machine.decide_matched(result, now), now)
        return 'match', result.remote_id

    if isinstance(decision, machine.Update):
        row.state = decision.state
        row.next_check_at = decision.next_check_at
        row.attempt = decision.attempt
        row.deadline = decision.deadline
        row.save(update_fields=['state', 'next_check_at', 'attempt', 'deadline'])
        if decision.state == JUDGING:
            _mirror_judging(row.submission)
        return 'update', None

    if isinstance(decision, machine.Done):
        row.state = DONE
        row.next_check_at = None
        row.deadline = None
        row.save(update_fields=['state', 'next_check_at', 'deadline'])
        _mirror_done(row.submission, decision.result, now)
        return 'done', None

    if isinstance(decision, machine.Abandon):
        submission = row.submission
        secret = submission.id_secret
        submission.delete()
        _post_on_commit('sub_%s' % secret, {'type': 'remote-abandoned'})
        return 'abandon', None

    if isinstance(decision, machine.Stale):
        row.state = STALE
        row.stale_reason = decision.reason
        row.next_check_at = None
        row.save(update_fields=['state', 'stale_reason', 'next_check_at'])
        _mirror_stale(row.submission, decision.reason)
        return 'stale', None

    raise ValueError('unknown decision %r' % (decision,))


def _post_on_commit(channel, message):
    on_commit(lambda: event.post(channel, message))


def _update_on_commit(submission, done=False):
    on_commit(lambda: judgeapi._post_update_submission(submission, done=done))


def _mirror_judging(submission):
    submission.status = 'G'
    submission.save(update_fields=['status'])
    _post_on_commit('sub_%s' % submission.id_secret, {'type': 'grading-begin'})
    _update_on_commit(submission)


def _mirror_done(submission, result, now):
    if result.result == 'CE':
        submission.status = 'CE'
        submission.result = 'CE'
        submission.judged_date = now
        submission.save(update_fields=['status', 'result', 'judged_date'])
        _post_on_commit('sub_%s' % submission.id_secret, {'type': 'compile-error'})
        _update_on_commit(submission, done=True)
        return

    problem = submission.problem
    points = round(result.case_points / result.case_total * problem.points, 3) if result.case_total > 0 else 0
    if not problem.partial and points != problem.points:
        points = 0

    submission.case_points = result.case_points
    submission.case_total = result.case_total
    submission.time = result.time
    submission.memory = result.memory
    submission.judged_date = now
    submission.status = 'D'
    submission.result = result.result
    submission.points = points
    submission.save()

    # Stats, contest results and events run after the row lock is released and the verdict is visible to readers.
    def finalize():
        finalize_graded_submission(submission, consumed_credit=None)
        judgeapi._post_update_submission(submission, done=True)
    on_commit(finalize)


def _mirror_stale(submission, reason):
    submission.status = 'IE'
    submission.result = 'IE'
    submission.error = str(dict(STALE_REASON_CHOICES).get(reason, reason))
    submission.save(update_fields=['status', 'result', 'error'])
    _post_on_commit('sub_%s' % submission.id_secret, {'type': 'internal-error'})
    _update_on_commit(submission, done=True)


def recheck(rows):
    """Admin action: send STALE rows back to searching or polling. Returns the number of rows rechecked."""
    now = timezone.now()
    pks = [row.pk for row in rows]
    count = 0
    with transaction.atomic():
        stale_rows = RemoteSubmission.objects.select_for_update().select_related('submission') \
            .filter(pk__in=pks, state=STALE)
        for row in stale_rows:
            submission = row.submission
            row.attempt = 0
            row.next_check_at = now
            row.stale_reason = ''
            if row.remote_id is None:
                row.state = SEARCHING
                row.deadline = now + timedelta(seconds=registry.get_remote_judge(row.judge).search_deadline)
                submission.status = 'QU'
            else:
                row.state = JUDGING
                row.deadline = now + JUDGING_DEADLINE
                submission.status = 'G'
            row.save()

            submission.result = None
            submission.error = None
            submission.save(update_fields=['status', 'result', 'error'])
            on_commit(lambda submission=submission: judgeapi._post_update_submission(submission))
            count += 1
    return count
