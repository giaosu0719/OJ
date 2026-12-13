import json
import os

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from reversion import revisions

from judge.forms import ProblemEditForm
from judge.models import OrganizationProblemTag, Problem, ProblemData, ProblemTestCase, Solution
from judge.remote_judge.registry import get_remote_judge, is_paused
from judge.services.problems import QuotaExceeded, check_can_create_org_problem, check_problem_data_limits, \
    compile_problem_data, create_org_problem
from judge.utils.problem_bundle import KIND_INTERACTIVE, KIND_LOCAL, KIND_REMOTE
from judge.utils.problem_defaults import default_problem_group

TEST_ZIP_NAME = 'tests.zip'
# The web data page's language for each checker extension (templates/problem/data.html).
CHECKER_LANGS = {'CPP': 'CPP20', 'JAVA': 'JAVA8'}


class BundleImportError(Exception):
    """The bundle cannot be imported. `status` is the HTTP status that fits; `errors` maps a location to a message.

    `code` is an optional machine-readable error code for the API (e.g. 'kind_mismatch').
    """

    def __init__(self, status, errors, code=None):
        super().__init__(errors)
        self.status = status
        self.errors = errors
        self.code = code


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


def _form_errors(form):
    return {'problem.yml:%s' % field: ' '.join(str(e) for e in errors) for field, errors in form.errors.items()}


def _validate_tags(tags):
    max_length = OrganizationProblemTag._meta.get_field('name').max_length
    return {'problem.yml:tags[%d]' % i: _('Tag is longer than %d characters.') % max_length
            for i, tag in enumerate(tags) if len(tag) > max_length}


def _existing_kind(problem):
    if problem.is_remote:
        return KIND_REMOTE
    if ProblemData.objects.filter(problem=problem, grader='interactive').exists():
        return KIND_INTERACTIVE
    return KIND_LOCAL


def _checker_args(custom_checker, file_name):
    """The checker arguments the web data page builds for a custom checker (templates/problem/data.html)."""
    ext = file_name.split('.')[-1].upper()
    args = {
        'files': file_name,
        'lang': CHECKER_LANGS.get(ext, ext),
        'type': custom_checker.type,
    }
    if custom_checker.type == 'testlib' and custom_checker.points_as_percentage:
        args['treat_checker_points_as_percentage'] = True
    return args


def _attach_checker_and_grader(data, bundle):
    """Set the checker and grader fields and attach (or clear) the custom files. Does not save."""
    if bundle.custom_checker is not None:
        checker_file = bundle.custom_checker.file
        file_name = os.path.basename(checker_file.name)
        data.checker = 'bridged'
        data.checker_args = json.dumps(_checker_args(bundle.custom_checker, file_name))
        data.custom_checker.save(file_name, ContentFile(checker_file.data), save=False)
    else:
        data.checker = bundle.checker
        # Empty arguments are stored as '' (as the web data page does), so init.yml gets `checker: standard`.
        # A `{name: standard, args: {}}` mapping makes the judge run the checker after an interactor accepts.
        data.checker_args = json.dumps(bundle.checker_args) if bundle.checker_args else ''
        data.custom_checker = None

    if bundle.kind == KIND_INTERACTIVE:
        interactor = bundle.interactor
        data.grader = 'interactive'
        data.grader_args = ''
        data.custom_grader.save(os.path.basename(interactor.name), ContentFile(interactor.data), save=False)
    else:
        data.grader = 'standard'
        data.custom_grader = None


def import_problem_bundle(user, organization, bundle, update=False, dry_run=False):
    """Create (or, with `update`, replace) an organization problem from a parsed `ProblemBundle`.

    The problem is organization-private and hidden; its editorial, if any, is hidden too. Returns a dict with
    `code`, `kind`, `remote_url` (remote problems, else None), `problem` (None on a dry run), `created`, `cases`
    (test case rows) and `warnings`. Raises `BundleImportError`.
    """
    existing = Problem.objects.filter(code=bundle.code).first()
    if existing is not None:
        if not update:
            raise BundleImportError(409, {'problem.yml:code': _('A problem with this code already exists.')})
        if existing.organization_id != organization.id or not existing.is_editable_by(user):
            raise BundleImportError(403, {'problem.yml:code': _('You cannot update this problem.')})
        if (_existing_kind(existing) == KIND_REMOTE) != (bundle.kind == KIND_REMOTE):
            raise BundleImportError(409, {'problem.yml:remote': _(
                'The problem kind cannot change: a remote problem cannot become a local or interactive one, '
                'and the other way round.')}, code='kind_mismatch')
    else:
        try:
            check_can_create_org_problem(organization)
        except QuotaExceeded:
            raise BundleImportError(400, {'bundle': _('The organization has reached its problem or storage quota.')})

    remote_code = remote_url = None
    warnings = []
    if bundle.kind == KIND_REMOTE:
        try:
            judge = get_remote_judge(bundle.remote_judge)
        except KeyError:
            raise BundleImportError(400, {'problem.yml:remote.judge': _('Unknown remote judge.')})
        try:
            remote_code = judge.parse_code(bundle.remote_code)
        except ValidationError as e:
            raise BundleImportError(400, {'problem.yml:remote.code': ' '.join(e.messages)})
        remote_url = judge.problem_url(remote_code)
        if is_paused(bundle.remote_judge):
            warnings.append(_('The remote judge %s is paused: submissions to this problem are not judged now.')
                            % bundle.remote_judge)

    rows = bundle.case_rows()
    target = existing or Problem(code=bundle.code, is_organization_private=True, organization=organization)
    try:
        check_problem_data_limits(user, target, len(rows))
    except ValidationError as e:
        raise BundleImportError(400, {'problem.yml:tests': ' '.join(e.messages)})

    errors = _validate_tags(bundle.tags)
    form = ProblemEditForm(data=_form_data(bundle, existing, default_problem_group()), instance=existing,
                           org_pk=organization.pk, user=user)
    if not form.is_valid():
        errors.update(_form_errors(form))
    if errors:
        raise BundleImportError(400, errors)

    result = {
        'code': bundle.code,
        'kind': bundle.kind,
        'remote_url': remote_url,
        'problem': None,
        'created': existing is None,
        'cases': len(rows),
        'warnings': warnings,
    }
    if dry_run:
        return result

    if bundle.kind == KIND_REMOTE:
        # ProblemEditForm does not show the remote fields: set them on the instance, so form.save() stores them.
        form.instance.remote_judge = bundle.remote_judge
        form.instance.remote_code = remote_code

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

        if bundle.kind == KIND_REMOTE:
            # Remote problems have no test data, checker or grader.
            result['problem'] = problem
            return result

        data, _created = ProblemData.objects.get_or_create(problem=problem)
        _attach_checker_and_grader(data, bundle)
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
