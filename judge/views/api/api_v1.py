"""API v1 for teachers: problem bundle import, verification submits and organization contests.

Every endpoint needs `Authorization: Bearer <token>`; `APIMiddleware` only accepts tokens of superusers.
"""
import json

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.forms.models import model_to_dict
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from judge.forms import ContestForm, ProblemSubmitForm, ProposeContestProblemFormSet
from judge.models import Contest, Language, Organization, Problem, ProblemData, Profile, Submission
from judge.services.bundles import BundleImportError, import_problem_bundle
from judge.services.contests import create_contest, update_contest
from judge.services.organizations import SlotsExceeded, add_members, can_manage_members, remove_members
from judge.services.submissions import SubmissionRejected, check_submission_allowed, create_submission
from judge.utils.problem_bundle import BundleError, parse_bundle

API_VERSION = '1.1'
CONTEST_PROBLEM_PREFIX = 'contest_problems'


class APIError(Exception):
    def __init__(self, status, code, message, fields=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or {}


def api_response(data, status=200):
    return JsonResponse({'api_version': API_VERSION, 'data': data}, status=status)


def api_error(status, code, message, fields=None):
    return JsonResponse({'api_version': API_VERSION, 'error': {
        'code': code,
        'message': message,
        'fields': fields or {},
    }}, status=status)


def form_errors(form, prefix=''):
    return {prefix + field: ' '.join(str(e) for e in errors) for field, errors in form.errors.items()}


@method_decorator(csrf_exempt, name='dispatch')
class APIView(View):
    http_method_names = ['get', 'post', 'patch']

    def dispatch(self, request, *args, **kwargs):
        # Only token requests: APIMiddleware sets the user from the token, a session cookie alone is refused.
        if not request.headers.get('authorization') or not request.user.is_authenticated:
            response = api_error(401, 'unauthorized', _('An API token is required.'))
            response['WWW-Authenticate'] = 'Bearer realm="API"'
            return response
        if not request.user.is_superuser:
            return api_error(403, 'forbidden', _('API access is for site administrators only.'))
        try:
            return super().dispatch(request, *args, **kwargs)
        except APIError as e:
            return api_error(e.status, e.code, e.message, e.fields)
        except Http404:
            return api_error(404, 'not_found', _('Not found.'))
        except PermissionDenied:
            return api_error(403, 'forbidden', _('Permission denied.'))

    def http_method_not_allowed(self, request, *args, **kwargs):
        return api_error(405, 'method_not_allowed', _('Method not allowed.'))

    def json_body(self):
        try:
            body = json.loads(self.request.body or b'{}')
        except ValueError:
            raise APIError(400, 'invalid_json', _('The request body is not valid JSON.'))
        if not isinstance(body, dict):
            raise APIError(400, 'invalid_json', _('The request body must be a JSON object.'))
        return body

    def get_organization(self, slug, permission):
        organization = get_object_or_404(Organization, slug=slug)
        user = self.request.user
        if not (organization.is_admin(user.profile) or user.has_perm('judge.edit_all_organization')) or \
                not user.has_perm(permission):
            raise PermissionDenied()
        return organization


def organization_data(organization):
    return {
        'slug': organization.slug,
        'name': organization.name,
        'prefix': ''.join(x for x in organization.slug.lower() if x.isalnum()) + '_',
        'max_problems': organization.max_problems,
        'current_problem_count': organization.current_problem_count,
        'max_storage': organization.max_storage,
        'current_storage': organization.current_storage,
    }


class APIMe(APIView):
    def get(self, request):
        profile = request.profile
        organizations = Organization.objects.all() if request.user.has_perm('judge.edit_all_organization') \
            else profile.admin_of.all()
        return api_response({
            'username': request.user.username,
            'organizations': [organization_data(org) for org in organizations.order_by('slug')],
        })


def as_bool(value):
    return str(value).lower() in ('1', 'true', 'yes', 'on')


class APIProblemImport(APIView):
    def post(self, request, slug):
        organization = self.get_organization(slug, 'judge.create_organization_problem')
        upload = request.FILES.get('bundle')
        if upload is None:
            raise APIError(400, 'invalid_bundle', _('Send the bundle as the multipart file field "bundle".'))
        try:
            bundle = parse_bundle(upload, settings.VNOJ_API_BUNDLE_MAX_SIZE)
        except BundleError as e:
            raise APIError(400, 'invalid_bundle', _('The bundle is invalid.'), e.errors)

        dry_run = as_bool(request.POST.get('dry_run', ''))
        try:
            result = import_problem_bundle(request.user, organization, bundle,
                                           update=as_bool(request.POST.get('update', '')), dry_run=dry_run)
        except BundleImportError as e:
            code = getattr(e, 'code', None) or {409: 'conflict', 403: 'forbidden'}.get(e.status, 'invalid_bundle')
            raise APIError(e.status, code, _('The bundle cannot be imported.'), e.errors)

        problem = result['problem']
        return api_response({
            'code': result['code'],
            'url': request.build_absolute_uri(problem.get_absolute_url()) if problem else None,
            'created': result['created'],
            'dry_run': dry_run,
            'cases': result['cases'],
            'warnings': result['warnings'],
            'kind': result.get('kind'),
            'remote_url': result.get('remote_url'),
            'solutions': {
                name: {'file': s.file, 'language': s.language, 'expect': s.expect}
                for name, s in bundle.solutions.items()
            },
        }, status=200 if dry_run or not result['created'] else 201)


def get_visible_problem(user, code):
    problem = get_object_or_404(Problem, code=code)
    if not problem.is_accessible_by(user, skip_contest_problem_check=True):
        raise Http404()
    return problem


def problem_data_or_none(problem):
    try:
        return problem.data_files
    except ProblemData.DoesNotExist:
        return None


def checker_data(data):
    """The built-in checker name, or `{type, file}` for a custom checker (bridged), as the data page stores it."""
    if data is None:
        return None
    if data.checker != 'bridged':
        return data.checker
    try:
        args = json.loads(data.checker_args or '{}')
    except ValueError:
        args = None
    if not isinstance(args, dict):
        return {'type': None, 'file': None}
    return {'type': args.get('type'), 'file': args.get('files')}


class APIProblemDetail(APIView):
    def get(self, request, code):
        problem = get_visible_problem(request.user, code)
        data = problem_data_or_none(problem)
        interactive = data is not None and data.grader == 'interactive'
        if problem.is_remote:
            kind = 'remote'
        elif interactive:
            kind = 'interactive'
        else:
            kind = 'local'
        return api_response({
            'code': problem.code,
            'name': problem.name,
            'time_limit': problem.time_limit,
            'memory_limit': problem.memory_limit,
            'points': problem.points,
            'partial': problem.partial,
            'is_public': problem.is_public,
            'organization': problem.organization.slug if problem.organization else None,
            'languages': list(problem.usable_languages.order_by('key').values_list('key', flat=True)),
            'cases': problem.cases.count(),
            'url': request.build_absolute_uri(problem.get_absolute_url()),
            'kind': kind,
            'remote_judge': problem.remote_judge or '',
            'remote_code': problem.remote_code or '',
            'checker': checker_data(data),
            'interactive': interactive,
        })


class APISubmissionCreate(APIView):
    def post(self, request, code):
        problem = get_visible_problem(request.user, code)
        if problem.is_remote:
            raise APIError(400, 'remote_problem', _('Remote problems are submitted on the remote site.'))
        body = self.json_body()
        language = Language.objects.filter(key=body.get('language')).first()
        if language is None:
            raise APIError(400, 'invalid_submission', _('Unknown language.'), {'language': _('Unknown language.')})

        form = ProblemSubmitForm(
            data={'language': language.id, 'source': body.get('source', ''), 'judge': ''},
            instance=Submission(user=request.profile, problem=problem),
        )
        form.fields['language'].queryset = problem.usable_languages
        if not form.is_valid():
            raise APIError(400, 'invalid_submission', _('The submission is invalid.'), form_errors(form))

        try:
            check_submission_allowed(request.user, problem, language)
        except SubmissionRejected as e:
            status = 429 if e.code == 'too_many_pending' else 403
            raise APIError(status, e.code, e.message or _('You cannot submit this language to this problem.'))

        # API submissions never count towards a contest the teacher may be in.
        submission = create_submission(request.profile, form.save(commit=False), form.cleaned_data['source'])
        return api_response({'id': submission.id, 'url': request.build_absolute_uri(
            submission.get_absolute_url())}, status=201)


class APISubmissionDetail(APIView):
    def get(self, request, pk):
        submission = get_object_or_404(Submission.objects.select_related('problem', 'language'), pk=pk)
        if not submission.can_see_detail(request.user):
            raise Http404()
        return api_response({
            'id': submission.id,
            'problem': submission.problem.code,
            'language': submission.language.key,
            'date': submission.date.isoformat(),
            'status': submission.status,
            'result': submission.result,
            'is_graded': submission.is_graded,
            'points': submission.points,
            'case_points': submission.case_points,
            'case_total': submission.case_total,
            'time': submission.time,
            'memory': submission.memory,
            'error': submission.error or '',
            'cases': [{
                'case': case.case,
                'batch': case.batch,
                'status': case.status,
                'time': case.time,
                'memory': case.memory,
                'points': case.points,
                'total': case.total,
            } for case in submission.test_cases.order_by('case')],
        })


CONTEST_FORM_FIELDS = list(ContestForm._meta.fields)


def contest_data(request, contest):
    return {
        'key': contest.key,
        'name': contest.name,
        'organization': contest.organization.slug if contest.organization else None,
        'start_time': contest.start_time.isoformat(),
        'end_time': contest.end_time.isoformat(),
        'is_visible': contest.is_visible,
        'is_private': contest.is_private,
        'format_name': contest.format_name,
        'description': contest.description,
        'private_contestants': list(contest.private_contestants.order_by('user__username')
                                    .values_list('user__username', flat=True)),
        'problems': [{
            'code': cp.problem.code,
            'points': cp.points,
            'order': cp.order,
            'max_submissions': cp.max_submissions,
        } for cp in contest.contest_problems.select_related('problem').order_by('order')],
        'url': request.build_absolute_uri(contest.get_absolute_url()),
    }


def parse_time(body, field, errors):
    value = body.get(field)
    parsed = parse_datetime(value) if isinstance(value, str) else None
    if parsed is None or timezone.is_naive(parsed):
        errors[field] = _('Use an ISO 8601 date and time with a time zone, e.g. 2026-12-14T08:00:00+07:00.')
        return None
    return parsed


def profile_ids(usernames, errors):
    if not isinstance(usernames, list):
        errors['private_contestants'] = _('Give a list of usernames.')
        return []
    found = dict(Profile.objects.filter(user__username__in=usernames).values_list('user__username', 'id'))
    missing = [name for name in usernames if name not in found]
    if missing:
        errors['private_contestants'] = _('Unknown users: %s') % ', '.join(map(str, missing))
    return list(found.values())


def json_bool(body, field, errors, default=False):
    """A JSON boolean from `body`. Strings such as "false" are refused, so they cannot publish by accident."""
    value = body.get(field, default)
    if not isinstance(value, bool):
        errors[field] = _('Use true or false.')
        return default
    return value


def problem_rows(entries, errors, field):
    """Turn `[{code, points, order, max_submissions}]` into rows of problem ids for the problem formset."""
    if not isinstance(entries, list):
        errors[field] = _('Give a list of problems.')
        return []
    codes = [entry.get('code') for entry in entries if isinstance(entry, dict)]
    ids = dict(Problem.objects.filter(code__in=codes).values_list('code', 'id'))
    rows = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or entry.get('code') not in ids:
            errors['%s[%d].code' % (field, i)] = _('No such problem.')
            continue
        rows.append({
            'problem': ids[entry['code']],
            'points': entry.get('points', ''),
            'order': entry.get('order', ''),
            'max_submissions': '' if entry.get('max_submissions') is None else entry['max_submissions'],
        })
    return rows


def formset_data(existing, new_rows):
    """POST-style data for `ProposeContestProblemFormSet`: `existing` = (ContestProblem, delete) pairs."""
    data = {
        '%s-TOTAL_FORMS' % CONTEST_PROBLEM_PREFIX: str(len(existing) + len(new_rows)),
        '%s-INITIAL_FORMS' % CONTEST_PROBLEM_PREFIX: str(len(existing)),
        '%s-MIN_NUM_FORMS' % CONTEST_PROBLEM_PREFIX: '0',
        '%s-MAX_NUM_FORMS' % CONTEST_PROBLEM_PREFIX: '1000',
    }
    rows = [({'id': cp.id, 'problem': cp.problem_id, 'points': cp.points, 'order': cp.order,
              'max_submissions': '' if cp.max_submissions is None else cp.max_submissions}, delete)
            for cp, delete in existing] + [(row, False) for row in new_rows]
    for i, (row, delete) in enumerate(rows):
        for key, value in row.items():
            data['%s-%d-%s' % (CONTEST_PROBLEM_PREFIX, i, key)] = value
        if delete:
            data['%s-%d-DELETE' % (CONTEST_PROBLEM_PREFIX, i)] = 'on'
    return data


def form_payload(values):
    """Drop False booleans and None, as a browser would not send them in a form post."""
    return {key: value for key, value in values.items() if value is not False and value is not None}


class APIContestCreate(APIView):
    def post(self, request, slug):
        organization = self.get_organization(slug, 'judge.create_private_contest')
        body = self.json_body()
        errors = {}

        values = {field: Contest._meta.get_field(field).get_default() for field in CONTEST_FORM_FIELDS}
        values.update({
            'key': body.get('key', ''),
            'name': body.get('name', ''),
            'description': body.get('description', ''),
            'format_name': body.get('format_name', 'default'),
            'is_private': json_bool(body, 'is_private', errors),
            'is_visible': False,
            'start_time': parse_time(body, 'start_time', errors),
            'end_time': parse_time(body, 'end_time', errors),
            'private_contestants': profile_ids(body.get('private_contestants', []), errors),
        })
        rows = problem_rows(body.get('problems', []), errors, 'problems')
        if errors:
            raise APIError(400, 'invalid_contest', _('The contest is invalid.'), errors)

        form = ContestForm(data=form_payload(values), org_pk=organization.pk, user=request.user)
        formset = ProposeContestProblemFormSet(data=formset_data([], rows), prefix=CONTEST_PROBLEM_PREFIX,
                                               form_kwargs={'user': request.user})
        validate_contest_forms(form, formset)

        if as_bool(body.get('dry_run', False)):
            return api_response({'key': values['key'], 'dry_run': True})
        contest = create_contest(request.user, form, formset, organization=organization)
        return api_response(contest_data(request, contest), status=201)


def validate_contest_forms(form, formset):
    errors = {}
    if not form.is_valid():
        errors.update(form_errors(form))
    if not formset.is_valid():
        for i, problem_form in enumerate(formset.forms):
            errors.update(form_errors(problem_form, 'problems[%d].' % i))
        for error in formset.non_form_errors():
            errors.setdefault('problems', str(error))
    if errors:
        raise APIError(400, 'invalid_contest', _('The contest is invalid.'), errors)


class ContestUpdateMixin:
    def get_contest(self, key):
        contest = get_object_or_404(Contest, key=key)
        if not contest.is_editable_by(self.request.user):
            raise Http404()
        return contest

    def update_contest(self, request, key):
        contest = self.get_contest(key)
        body = self.json_body()
        errors = {}

        values = model_to_dict(contest, fields=CONTEST_FORM_FIELDS)
        values['private_contestants'] = [profile.id for profile in values['private_contestants']]
        for field in ('name', 'description'):
            if field in body:
                values[field] = body[field]
        for field in ('is_visible', 'is_private'):
            if field in body:
                values[field] = json_bool(body, field, errors)
        for field in ('start_time', 'end_time'):
            if field in body:
                values[field] = parse_time(body, field, errors)
        if 'private_contestants' in body:
            values['private_contestants'] = profile_ids(body['private_contestants'], errors)

        existing = list(contest.contest_problems.select_related('problem').order_by('id'))
        remove = body.get('remove_problems', [])
        if not isinstance(remove, list):
            errors['remove_problems'] = _('Give a list of problem codes.')
            remove = []
        current_codes = {cp.problem.code for cp in existing}
        for code in remove:
            if code not in current_codes:
                errors['remove_problems'] = _('Not in this contest: %s') % code
        if remove and contest.start_time <= timezone.now():
            raise APIError(409, 'contest_started', _('Problems cannot be removed from a contest that has started.'))

        rows = problem_rows(body.get('add_problems', []), errors, 'add_problems')
        current_ids = {cp.problem_id for cp in existing}
        for i, row in enumerate(rows):
            if row['problem'] in current_ids:
                errors['add_problems[%d].code' % i] = _('Already in this contest.')
        if errors:
            raise APIError(400, 'invalid_contest', _('The contest is invalid.'), errors)

        org_pk = contest.organization_id if contest.organization_id else None
        form = ContestForm(data=form_payload(values), instance=contest, org_pk=org_pk, user=request.user)
        formset = ProposeContestProblemFormSet(
            data=formset_data([(cp, cp.problem.code in remove) for cp in existing], rows),
            instance=contest, prefix=CONTEST_PROBLEM_PREFIX, form_kwargs={'user': request.user},
            queryset=contest.contest_problems.order_by('id'),
        )
        validate_contest_forms(form, formset)
        update_contest(request.user, contest, form, formset)
        contest.refresh_from_db()
        return api_response(contest_data(request, contest))


class APIContestDetail(ContestUpdateMixin, APIView):
    def get(self, request, key):
        return api_response(contest_data(request, self.get_contest(key)))

    def patch(self, request, key):
        return self.update_contest(request, key)


def get_manageable_organization(request, slug):
    organization = get_object_or_404(Organization, slug=slug)
    if not can_manage_members(request.user, organization):
        raise PermissionDenied()
    return organization


def usernames_body(body):
    """`usernames` from a JSON body: a list of non-empty strings, without repeats."""
    usernames = body.get('usernames')
    if not isinstance(usernames, list) or not all(isinstance(name, str) and name for name in usernames):
        raise APIError(400, 'invalid_members', _('The request is invalid.'),
                       {'usernames': _('Give a list of usernames.')})
    return list(dict.fromkeys(usernames))


class APIOrgMembers(APIView):
    """GET: members of the organization. POST: add existing users (PLAN_v2 §5)."""

    def get(self, request, slug):
        organization = get_manageable_organization(request, slug)
        admin_ids = set(organization.admins.values_list('id', flat=True))
        members = organization.members.select_related('user').order_by('user__username')
        return api_response([{
            'username': profile.user.username,
            'is_admin': profile.id in admin_ids,
        } for profile in members])

    def post(self, request, slug):
        organization = get_manageable_organization(request, slug)
        body = self.json_body()
        errors = {}
        dry_run = json_bool(body, 'dry_run', errors)
        usernames = usernames_body(body)
        if errors:
            raise APIError(400, 'invalid_members', _('The request is invalid.'), errors)

        try:
            result = add_members(organization, usernames, dry_run=dry_run)
        except SlotsExceeded as e:
            raise APIError(400, 'slots_exceeded', _('Only %d more members fit in this organization. '
                                                    'Nobody was added.') % e.can_add)
        return api_response({
            'added': result.added,
            'already_members': result.already_members,
            'not_found': result.not_found,
            'over_org_limit': result.over_org_limit,
            'dry_run': dry_run,
        })


class APIOrgMembersRemove(APIView):
    """POST: remove members; admins are never removed (PLAN_v2 §5)."""

    def post(self, request, slug):
        organization = get_manageable_organization(request, slug)
        usernames = usernames_body(self.json_body())
        result = remove_members(organization, usernames)
        return api_response({
            'removed': result.removed,
            'not_members': result.not_members,
            'admins': result.admins,
            'not_found': result.not_found,
        })


class APIContestUpdate(ContestUpdateMixin, APIView):
    """POST alias of `PATCH /api/v1/contests/<key>` for proxies that reject PATCH (PLAN_v2 E12)."""

    def post(self, request, key):
        return self.update_contest(request, key)
