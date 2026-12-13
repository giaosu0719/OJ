import json

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from reversion import revisions

from judge.forms import ProblemEditForm
from judge.models import OrganizationProblemTag, Problem, ProblemData, ProblemGroup, ProblemTestCase, Solution
from judge.services.problems import QuotaExceeded, check_can_create_org_problem, check_problem_data_limits, \
    compile_problem_data, create_org_problem

TEST_ZIP_NAME = 'tests.zip'


class BundleImportError(Exception):
    """The bundle cannot be imported. `status` is the HTTP status that fits; `errors` maps a location to a message."""

    def __init__(self, status, errors):
        super().__init__(errors)
        self.status = status
        self.errors = errors


def _default(field):
    return Problem._meta.get_field(field).get_default()


def _form_data(bundle, existing, group):
    data = {
        'code': bundle.code,
        'name': bundle.name,
        'time_limit': bundle.time_limit,
        'memory_limit': bundle.memory_limit,
        'points': bundle.points,
        'partial': bundle.partial,
        'description': bundle.statement,
        'is_public': False,
        'group': group.pk if group else None,
        'submission_source_visibility_mode': _default('submission_source_visibility_mode'),
        'testcase_visibility_mode': _default('testcase_visibility_mode'),
        'source': '',
    }
    if existing is not None:
        # Keep what the bundle does not describe as it is on the site.
        data['is_public'] = existing.is_public
        data['group'] = existing.group_id
        data['submission_source_visibility_mode'] = existing.submission_source_visibility_mode
        data['testcase_visibility_mode'] = existing.testcase_visibility_mode
        data['source'] = existing.source
        data['testers'] = list(existing.testers.values_list('id', flat=True))
    return data


def _default_group():
    try:
        return ProblemGroup.objects.get(name='Uncategorized')
    except ProblemGroup.DoesNotExist:
        return ProblemGroup.objects.order_by('id').first()


def _form_errors(form):
    return {'problem.yml:%s' % field: ' '.join(str(e) for e in errors) for field, errors in form.errors.items()}


def _validate_tags(tags):
    max_length = OrganizationProblemTag._meta.get_field('name').max_length
    return {'problem.yml:tags[%d]' % i: _('Tag is longer than %d characters.') % max_length
            for i, tag in enumerate(tags) if len(tag) > max_length}


def import_problem_bundle(user, organization, bundle, update=False, dry_run=False):
    """Create (or, with `update`, replace) an organization problem from a parsed `ProblemBundle`.

    The problem is organization-private and hidden; its editorial, if any, is hidden too. Returns a dict with
    `code`, `problem` (None on a dry run), `created`, `cases` (test case rows) and `warnings`.
    Raises `BundleImportError`.
    """
    existing = Problem.objects.filter(code=bundle.code).first()
    if existing is not None:
        if not update:
            raise BundleImportError(409, {'problem.yml:code': _('A problem with this code already exists.')})
        if existing.organization_id != organization.id or not existing.is_editable_by(user):
            raise BundleImportError(403, {'problem.yml:code': _('You cannot update this problem.')})
    else:
        try:
            check_can_create_org_problem(organization)
        except QuotaExceeded:
            raise BundleImportError(400, {'bundle': _('The organization has reached its problem or storage quota.')})

    rows = bundle.case_rows()
    target = existing or Problem(code=bundle.code, is_organization_private=True, organization=organization)
    try:
        check_problem_data_limits(user, target, len(rows))
    except ValidationError as e:
        raise BundleImportError(400, {'problem.yml:tests': ' '.join(e.messages)})

    errors = _validate_tags(bundle.tags)
    form = ProblemEditForm(data=_form_data(bundle, existing, _default_group()), instance=existing,
                           org_pk=organization.pk, user=user)
    if not form.is_valid():
        errors.update(_form_errors(form))
    if errors:
        raise BundleImportError(400, errors)

    result = {'code': bundle.code, 'problem': None, 'created': existing is None, 'cases': len(rows), 'warnings': []}
    if dry_run:
        return result

    if existing is None:
        problem = create_org_problem(user, organization, form)
    else:
        with revisions.create_revision(atomic=True):
            problem = form.save()
            revisions.set_comment(_('Updated from a problem bundle'))
            revisions.set_user(user)

    with transaction.atomic():
        problem.tags.set([
            OrganizationProblemTag.objects.get_or_create(organization=organization, name=name)[0]
            for name in bundle.tags
        ])

        if bundle.editorial:
            solution, _created = Solution.objects.update_or_create(problem=problem, defaults={
                'content': bundle.editorial,
                'is_public': False,
                'publish_on': timezone.now(),
            })
            solution.authors.add(user.profile)
        else:
            Solution.objects.filter(problem=problem).delete()

        data, _created = ProblemData.objects.get_or_create(problem=problem)
        data.checker = bundle.checker
        data.checker_args = json.dumps(bundle.checker_args)
        data.grader = 'standard'
        data.zipfile.save(TEST_ZIP_NAME, ContentFile(bundle.test_zip), save=False)
        data.save()

        ProblemTestCase.objects.filter(dataset=problem).delete()
        ProblemTestCase.objects.bulk_create([
            ProblemTestCase(
                dataset=problem, order=order, type=row['type'], input_file=row['input_file'],
                output_file=row['output_file'], points=row['points'], is_pretest=row['is_pretest'],
            ) for order, row in enumerate(rows, 1)
        ])

    files = sorted(({row['input_file'] for row in rows} | {row['output_file'] for row in rows}) - {''})
    feedback = compile_problem_data(problem, data, files)
    if feedback:
        result['warnings'].append(feedback)
    result['problem'] = problem
    return result
