from datetime import timedelta

from django.conf import settings

REMOTE_LANGUAGE_KEY = 'REMOTE'
# Used when the REMOTE language row is missing, e.g. after `loaddata language_all` on a fresh install reused its id.
REMOTE_LANGUAGE_DEFAULTS = {
    'name': 'Remote',
    'short_name': 'Remote',
    'common_name': 'Remote',
    'ace': 'text',
    'pygments': 'text',
    'template': '',
    'info': '',
    'description': 'Submitted on a remote judge.',
    'extension': 'txt',
    'include_in_problem': False,
    'file_only': False,
}

WINDOW = timedelta(seconds=getattr(settings, 'REMOTE_JUDGE_WINDOW', 60))
SKEW = timedelta(seconds=getattr(settings, 'REMOTE_JUDGE_SKEW', 5))
VERIFY_WINDOW = timedelta(seconds=getattr(settings, 'REMOTE_JUDGE_VERIFY_WINDOW', 300))

# Delay before retrying after a failed fetch (does not advance the backoff schedule).
RETRY = timedelta(seconds=30)

QUEUED_DELAYS = [60, 120, 240, 300]
QUEUED_DEADLINE = timedelta(minutes=30)
JUDGING_DELAYS = [15, 30, 60, 120, 240, 300]
JUDGING_DEADLINE = timedelta(minutes=20)

# RemoteSubmission.state
SEARCHING = 'SEARCHING'
QUEUED = 'QUEUED'
JUDGING = 'JUDGING'
DONE = 'DONE'
STALE = 'STALE'
STATE_CHOICES = (
    (SEARCHING, 'Searching'),
    (QUEUED, 'Queued'),
    (JUDGING, 'Judging'),
    (DONE, 'Done'),
    (STALE, 'Stale'),
)
PENDING_STATES = (SEARCHING, QUEUED, JUDGING)

# RemoteSubmission.stale_reason
FETCH_FAILED = 'fetch_failed'
QUEUE_TIMEOUT = 'queue_timeout'
JUDGING_TIMEOUT = 'judging_timeout'
NOT_LISTED = 'not_listed'
STALE_REASON_CHOICES = (
    (FETCH_FAILED, 'Remote site could not be reached'),
    (QUEUE_TIMEOUT, 'Waited too long in the remote queue'),
    (JUDGING_TIMEOUT, 'Remote judging took too long'),
    (NOT_LISTED, 'Remote submission disappeared from the listing'),
)

# Our result codes a remote site may report (subset of judge.models.submission.SUBMISSION_RESULT).
RESULT_CODES = frozenset(('AC', 'PAC', 'WA', 'TLE', 'MLE', 'OLE', 'IR', 'RTE', 'CE', 'IE', 'SC', 'AB'))
