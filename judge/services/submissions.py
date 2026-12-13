from django.conf import settings
from django.db import transaction
from django.utils.translation import gettext as _

from judge.models import ContestSubmission, Submission, SubmissionSource


class SubmissionRejected(Exception):
    """A submission the site does not accept. `code` says why; `message` is shown to the user."""

    def __init__(self, code, message=''):
        super().__init__(message or code)
        self.code = code
        self.message = message


def check_submission_allowed(user, problem, language, contest_problem=None, remaining_submission_count=None):
    """Raise `SubmissionRejected` unless `user` may submit `language` to `problem` right now.

    `contest_problem` is the problem in the user's current contest, if any; `remaining_submission_count` is what is
    left of that contest problem's submission limit (`None` = no limit).
    """
    profile = user.profile
    if (
        not user.has_perm('judge.spam_submission') and
        Submission.objects.filter(user=profile, rejudged_date__isnull=True)
                          .exclude(status__in=['D', 'IE', 'CE', 'AB']).count() >= settings.DMOJ_SUBMISSION_LIMIT
    ):
        raise SubmissionRejected('too_many_pending', _('You submitted too many submissions.'))

    if not problem.allowed_languages.filter(id=language.id).exists():
        raise SubmissionRejected('language_not_allowed')

    if not user.is_superuser and problem.banned_users.filter(id=profile.id).exists():
        raise SubmissionRejected('banned', _('You have been declared persona non grata for this problem. '
                                             'You are permanently barred from submitting to this problem.'))

    # Must check for zero and not None. None means infinite submissions remaining.
    if remaining_submission_count == 0:
        raise SubmissionRejected('submission_limit', _('You have exceeded the submission limit for this problem.'))

    if settings.VNOJ_ENABLE_ORGANIZATION_CREDIT_LIMITATION:
        # The problem's organization pays; otherwise the organization of the contest it is submitted in.
        organization = None
        if problem.is_organization_private:
            organization = problem.organization

        if organization is None and contest_problem is not None:
            contest_object = profile.current_contest.contest
            if contest_object.is_organization_private:
                organization = contest_object.organization

        if organization is not None and not organization.has_credit_left():
            raise SubmissionRejected(
                'no_credit',
                _('The organization %s has no credit left to execute this submission. '
                  'Ask the organization to buy more credit.') % organization.name,
            )


def create_submission(profile, submission, source, contest_problem=None, judge_id=None, source_url=''):
    """Save `submission` (an unsaved `Submission` with user, problem and language set) and send it to a judge.

    With `contest_problem`, the submission counts in the user's current contest participation.
    """
    with transaction.atomic():
        if contest_problem is not None:
            # Use the contest object from current_contest.contest because we already use it
            # in profile.update_contest().
            submission.contest_object = profile.current_contest.contest
            if profile.current_contest.live:
                submission.locked_after = submission.contest_object.locked_after
            submission.save()
            ContestSubmission(
                submission=submission,
                problem=contest_problem,
                participation=profile.current_contest,
            ).save()
        else:
            submission.save()

        submission_source = SubmissionSource(submission=submission, source=source + source_url)
        submission_source.save()

    # Save a query.
    submission.source = submission_source
    submission.judge(force_judge=True, judge_id=judge_id)
    return submission
