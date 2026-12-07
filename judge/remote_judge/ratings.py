"""Ratings of linked handles, shown on profiles. Refreshed in the background so profile views never call out."""
import logging
import time
from collections import defaultdict
from datetime import timedelta

from django.core.cache import cache
from django.db.models import F, Q
from django.utils import timezone

from judge.models import RemoteAccount
from judge.remote_judge.registry import get_remote_judge, paused_judges

logger = logging.getLogger('judge.remote_judge')

LOCK_KEY = 'remote_judge:ratings'
MAX_AGE = timedelta(hours=24)
# Accounts per site per run; at most this many requests on sites read one handle at a time.
PER_SITE = 20
# Wall-clock budget of one run, so it never holds a Celery worker (or the sites' request budgets) for long.
TIME_BUDGET = 120


def refresh_ratings(now=None, max_age=MAX_AGE, per_site=PER_SITE, wait=5.0, time_budget=TIME_BUDGET):
    """Refresh the ratings of verified accounts not checked within `max_age`. Returns the number refreshed."""
    # The lock outlives the budget plus one slow request.
    if not cache.add(LOCK_KEY, 1, timeout=time_budget + 60):
        return 0
    try:
        return _refresh(now or timezone.now(), max_age, per_site, wait, time.monotonic() + time_budget)
    finally:
        cache.delete(LOCK_KEY)


def _refresh(now, max_age, per_site, wait, deadline):
    due = (RemoteAccount.objects.filter(verified_at__isnull=False)
           .filter(Q(rating_checked_at__isnull=True) | Q(rating_checked_at__lt=now - max_age))
           .exclude(judge__in=paused_judges())
           .order_by(F('rating_checked_at').asc(nulls_first=True), 'id'))
    by_judge = defaultdict(list)
    for account in due:
        if len(by_judge[account.judge]) < per_site:
            by_judge[account.judge].append(account)

    refreshed = 0
    for judge, accounts in by_judge.items():
        if time.monotonic() >= deadline:
            break
        try:
            ratings = get_remote_judge(judge).fetch_ratings([account.handle for account in accounts], wait=wait,
                                                            deadline=deadline)
        except Exception:
            logger.exception('%s: refreshing ratings failed', judge)
            continue
        for account in accounts:
            rating = ratings.get(account.handle)
            if rating is None:
                continue
            # The handle may have been unlinked or re-verified meanwhile.
            refreshed += RemoteAccount.objects.filter(
                id=account.id, handle=account.handle, verified_at__isnull=False,
            ).update(rating=rating.rating, rating_class=rating.css_class, rating_checked_at=now)
        logger.info('%s: refreshed %d of %d ratings', judge, len(ratings), len(accounts))
    return refreshed
