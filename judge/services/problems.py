from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext as _
from reversion import revisions

from judge.models import Language
from judge.tasks import on_new_problem
from judge.utils.problem_data import ProblemDataCompiler


class QuotaExceeded(Exception):
    """The organization has reached its problem or storage quota."""

    def __init__(self, organization):
        super().__init__(organization)
        self.organization = organization


def check_can_create_org_problem(organization):
    if settings.VNOJ_QUOTA_ENFORCEMENT_ENABLED and not organization.can_create_problem():
        raise QuotaExceeded(organization)


def create_org_problem(user, organization, form, statement_file=None):
    """Save a valid `ProblemEditForm` (built with `org_pk`) as a new organization-private problem.

    Raises `QuotaExceeded` when the organization cannot take another problem.
    """
    check_can_create_org_problem(organization)
    with revisions.create_revision(atomic=True):
        problem = form.save()
        problem.authors.add(user.profile)
        problem.allowed_languages.set(Language.objects.filter(include_in_problem=True))

        problem.is_organization_private = True
        problem.organization = organization
        problem.date = timezone.now()
        if statement_file is not None:
            from judge.views.widgets import pdf_statement_uploader
            problem.pdf_url = pdf_statement_uploader(statement_file)
        problem.save()

        revisions.set_comment(_('Created on site'))
        revisions.set_user(user)

    on_new_problem.delay(problem.code)
    return problem


def check_problem_data_limits(user, problem, case_count):
    """Raise `ValidationError` if `case_count` test case rows or more data would break the site's limits."""
    if case_count > settings.VNOJ_TESTCASE_HARD_LIMIT and not user.has_perm('judge.create_mass_testcases'):
        raise ValidationError(
            _('Too many testcases, number of testcases must not exceed %s') % settings.VNOJ_TESTCASE_HARD_LIMIT,
            code='too_many_testcases',
        )

    if problem.is_organization_private and problem.organization:
        org = problem.organization
        if settings.VNOJ_QUOTA_ENFORCEMENT_ENABLED and not org.can_upload_data():
            raise ValidationError(
                _('Storage limit exceeded for organization "%(org)s". '
                  'Please delete some test data before uploading more.'),
                code='storage_exceeded',
                params={'org': org.name},
            )


def compile_problem_data(problem, data, files):
    """Write `init.yml` for the judges from the problem's saved test cases.

    Returns the compiler's feedback: an empty string on success, otherwise the error (as the data page shows it).
    """
    ProblemDataCompiler.generate(problem, data, problem.cases.order_by('order'), files)
    return data.feedback
