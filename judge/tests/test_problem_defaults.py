from django.conf import settings
from django.contrib import admin
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from judge.admin.problem import ProblemAdmin
from judge.models import Language, Problem, ProblemGroup, ProblemType
from judge.models.tests.util import create_organization, create_problem_group, create_problem_type, create_user
from judge.utils.problem_defaults import default_languages, default_problem_group, default_problem_type, \
    problem_initial
from judge.views.organization import ProblemCreateOrganization
from judge.views.problem import ProblemCreate


def _make_language(key, include_in_problem):
    language, _ = Language.objects.get_or_create(key=key, defaults={
        'name': key, 'short_name': key, 'common_name': key, 'ace': 'text', 'pygments': 'text',
        'template': '', 'include_in_problem': include_in_problem,
    })
    language.include_in_problem = include_in_problem
    language.save()
    return language


class ProblemInitialTest(TestCase):
    def setUp(self):
        ProblemGroup.objects.all().delete()
        ProblemType.objects.all().delete()

    def test_values_match_settings(self):
        initial = problem_initial()
        self.assertEqual(initial['time_limit'], settings.DMOJ_PROBLEM_DEFAULT_TIME_LIMIT)
        self.assertEqual(initial['memory_limit'], settings.DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT)
        self.assertEqual(initial['points'], settings.DMOJ_PROBLEM_DEFAULT_POINTS)
        self.assertEqual(initial['partial'], settings.DMOJ_PROBLEM_DEFAULT_PARTIAL)

    @override_settings(DMOJ_PROBLEM_DEFAULT_TIME_LIMIT=2.5)
    def test_settings_override_changes_time_limit(self):
        self.assertEqual(problem_initial()['time_limit'], 2.5)

    def test_group_prefers_uncategorized(self):
        create_problem_group(name='Other')
        uncategorized = create_problem_group(name='Uncategorized')
        self.assertEqual(problem_initial()['group'], uncategorized.pk)
        self.assertEqual(default_problem_group(), uncategorized)

    def test_group_falls_back_to_lowest_id(self):
        first = create_problem_group(name='Alpha')
        create_problem_group(name='Beta')
        self.assertEqual(problem_initial()['group'], first.pk)

    def test_group_key_omitted_when_table_empty(self):
        self.assertIsNone(default_problem_group())
        self.assertNotIn('group', problem_initial())

    def test_type_prefers_uncategorized(self):
        create_problem_type(name='Other')
        uncategorized = create_problem_type(name='uncategorized')
        self.assertEqual(problem_initial()['types'], [uncategorized.pk])
        self.assertEqual(default_problem_type(), uncategorized)

    def test_type_falls_back_to_lowest_id(self):
        first = create_problem_type(name='Alpha')
        create_problem_type(name='Beta')
        self.assertEqual(problem_initial()['types'], [first.pk])

    def test_types_key_omitted_when_table_empty(self):
        self.assertIsNone(default_problem_type())
        self.assertNotIn('types', problem_initial())

    def test_defaults_pass_model_validators(self):
        initial = problem_initial()
        field = Problem._meta.get_field
        field('time_limit').run_validators(initial['time_limit'])
        field('memory_limit').run_validators(initial['memory_limit'])
        field('points').run_validators(initial['points'])
        self.assertLessEqual(initial['time_limit'], settings.VNOJ_PROBLEM_TIMELIMIT_LIMIT)


class ProblemCreatePageTest(TestCase):
    def setUp(self):
        self.user = create_user(username='creator', is_superuser=True)
        self.url = reverse('problem_create')

    def _initial(self):
        request = RequestFactory().get(self.url)
        request.user = self.user
        request.misc_config = {'description_example': 'example'}
        view = ProblemCreate()
        view.setup(request)
        return view.get_initial()

    def test_page_renders_with_defaults(self):
        create_problem_group(name='Uncategorized')
        create_problem_type(name='uncategorized')
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

        initial = self._initial()
        self.assertEqual(initial['time_limit'], settings.DMOJ_PROBLEM_DEFAULT_TIME_LIMIT)
        self.assertEqual(initial['memory_limit'], 262144)
        self.assertEqual(initial['points'], 0)
        self.assertFalse(initial['partial'])
        self.assertEqual(initial['group'], ProblemGroup.objects.get(name='Uncategorized').pk)
        self.assertEqual(initial['types'], [ProblemType.objects.get(name='uncategorized').pk])
        self.assertEqual(initial['description'], 'example')

    def test_page_renders_with_empty_group_and_type_tables(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        initial = self._initial()
        self.assertNotIn('group', initial)
        self.assertNotIn('types', initial)

    def test_post_built_from_initial_creates_problem(self):
        group = create_problem_group(name='Uncategorized')
        problem_type = create_problem_type(name='uncategorized')
        self.client.force_login(self.user)

        initial = self._initial()
        data = {key: value for key, value in initial.items() if value is not False}
        data.update({
            'code': 'defaults_test', 'name': 'Defaults test', 'description': 'Body',
            'submission_source_visibility_mode': 'F', 'testcase_visibility_mode': 'O',
            'testcase_result_visibility_mode': 'A',
        })
        response = self.client.post(self.url, data)

        if response.status_code != 302:
            self.fail(response.context['form'].errors)
        problem = Problem.objects.get(code='defaults_test')
        self.assertEqual(problem.time_limit, 1.0)
        self.assertEqual(problem.memory_limit, 262144)
        self.assertEqual(problem.points, 0)
        self.assertFalse(problem.partial)
        self.assertEqual(problem.group, group)
        self.assertEqual(list(problem.types.all()), [problem_type])


class OrganizationProblemCreatePageTest(TestCase):
    def setUp(self):
        self.user = create_user(username='org_admin', is_superuser=True)
        self.org = create_organization(name='Defaults Org', slug='defaults-org', admins=['org_admin'])
        create_problem_group(name='Uncategorized')

    def test_organization_create_page_initial(self):
        self.client.force_login(self.user)
        url = reverse('problem_create_organization', args=[self.org.slug])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        request = RequestFactory().get(url)
        request.user = self.user
        request.misc_config = {'description_example': ''}
        view = ProblemCreateOrganization()
        view.setup(request, slug=self.org.slug)
        view.organization = self.org
        initial = view.get_initial()
        self.assertEqual(initial['time_limit'], settings.DMOJ_PROBLEM_DEFAULT_TIME_LIMIT)
        self.assertEqual(initial['memory_limit'], 262144)
        self.assertEqual(initial['group'], ProblemGroup.objects.get(name='Uncategorized').pk)
        self.assertEqual(initial['code'], 'defaultsorg_')


class ProblemAdminDefaultsTest(TestCase):
    def setUp(self):
        self.user = create_user(username='admin_user', is_superuser=True, is_staff=True)
        self.model_admin = ProblemAdmin(Problem, admin.site)
        self.language = _make_language('TDL1', include_in_problem=True)
        _make_language('TDL2', include_in_problem=False)

    def _request(self, query=''):
        request = RequestFactory().get(reverse('admin:judge_problem_add') + query)
        request.user = self.user
        return request

    def test_add_page_renders(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('admin:judge_problem_add'))
        self.assertEqual(response.status_code, 200)

    def test_initial_data_contains_defaults_and_languages(self):
        initial = self.model_admin.get_changeform_initial_data(self._request())
        self.assertEqual(initial['time_limit'], settings.DMOJ_PROBLEM_DEFAULT_TIME_LIMIT)
        self.assertEqual(initial['memory_limit'], settings.DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT)
        self.assertEqual(initial['points'], settings.DMOJ_PROBLEM_DEFAULT_POINTS)
        self.assertEqual(initial['partial'], settings.DMOJ_PROBLEM_DEFAULT_PARTIAL)
        self.assertEqual(sorted(initial['allowed_languages']),
                         sorted(default_languages().values_list('pk', flat=True)))
        self.assertIn(self.language.pk, initial['allowed_languages'])

    def test_get_param_overrides_default(self):
        initial = self.model_admin.get_changeform_initial_data(self._request('?time_limit=3'))
        self.assertEqual(float(initial['time_limit']), 3.0)
