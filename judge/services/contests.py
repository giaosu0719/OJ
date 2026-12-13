from django.utils.translation import gettext as _
from reversion import revisions

from judge.tasks import on_new_contest


def _save_contest_problems(contest, problem_formset):
    for problem in problem_formset.save(commit=False):
        problem.contest = contest
        problem.save()


def create_contest(user, form, problem_formset, organization=None):
    """Save a valid `ContestForm` and `ProposeContestProblemFormSet` as a new contest authored by `user`.

    With `organization`, the contest is private to that organization.
    """
    with revisions.create_revision(atomic=True):
        contest = form.save()
        contest.authors.add(user.profile)
        if organization is not None:
            contest.is_organization_private = True
            contest.organization = organization
        contest.save()
        _save_contest_problems(contest, problem_formset)

        revisions.set_comment(_('Created on site'))
        revisions.set_user(user)

    on_new_contest.delay(contest.key)
    return contest


def update_contest(user, contest, form, problem_formset):
    """Save a valid `ContestForm` and `ProposeContestProblemFormSet` for an existing contest."""
    with revisions.create_revision(atomic=True):
        form.save()
        problems = problem_formset.save(commit=False)

        for problem in problem_formset.deleted_objects:
            problem.delete()

        for problem in problems:
            problem.contest = contest
            problem.save()

        revisions.set_comment(_('Edited from site'))
        revisions.set_user(user)
    return contest
