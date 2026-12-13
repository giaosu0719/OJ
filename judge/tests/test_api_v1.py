import io
import json
import os
import shutil
import zipfile
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import Contest, ContestParticipation, Judge, Language, Problem, ProblemData, ProblemTestCase, \
    Solution, Submission
from judge.models.tests.util import create_organization, create_problem_group, create_user

PROBLEM_YML = """\
format: 1
code: {code}
name: Sum of two numbers
time_limit: 1.0
memory_limit: 262144
points: 1
statement: statement.md
editorial: editorial.md
tags: [math]
tests:
  - {{in: tests/01.in, out: tests/01.out, points: 0, pretest: true}}
  - batch: {{points: 40}}
    cases:
      - {{in: tests/02.in, out: tests/02.out}}
      - {{in: tests/03.in, out: tests/03.out}}
  - {{in: tests/04.in, out: tests/04.out, points: 60}}
solutions:
  main: {{file: solutions/main.cpp, language: CPP17}}
"""


def make_bundle(code, yml=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('problem.yml', yml if yml is not None else PROBLEM_YML.format(code=code))
        archive.writestr('statement.md', 'Add $a$ and $b$.')
        archive.writestr('editorial.md', 'Just add them.')
        archive.writestr('solutions/main.cpp', 'int main() {}')
        for i in range(1, 5):
            archive.writestr('tests/%02d.in' % i, '1 %d\n' % i)
            archive.writestr('tests/%02d.out' % i, '%d\n' % (i + 1))
    return SimpleUploadedFile('problem.zip', buffer.getvalue(), content_type='application/zip')


class APIv1TestMixin:
    fixtures = ['language_all.json']

    def setUp(self):
        self.admin = create_user(username='teacher', is_superuser=True, is_staff=True)
        self.student = create_user(username='student')
        self.outsider = create_user(username='outsider')
        self.org = create_organization(name='class1', admins=('teacher',))
        self.student.profile.organizations.add(self.org)
        create_problem_group(name='Uncategorized')
        self.token = self.admin.profile.generate_api_token()
        self.codes = []

    def tearDown(self):
        for code in self.codes:
            shutil.rmtree(os.path.join(settings.DMOJ_PROBLEM_DATA_ROOT, code), ignore_errors=True)

    def api(self, method, url, data=None, token=None, **kwargs):
        headers = {'HTTP_AUTHORIZATION': 'Bearer %s' % (token or self.token)}
        if method in ('post', 'patch') and data is not None and not kwargs.pop('multipart', False):
            return getattr(self.client, method)(url, data=json.dumps(data), content_type='application/json',
                                                **headers, **kwargs)
        return getattr(self.client, method)(url, data=data, **headers, **kwargs)

    def import_bundle(self, code='class1_sum', **fields):
        self.codes.append(code)
        data = {'bundle': make_bundle(code)}
        data.update(fields)
        return self.api('post', reverse('api_v1_problem_import', args=['class1']), data, multipart=True)


class APIv1AuthTest(APIv1TestMixin, TestCase):
    def test_no_token(self):
        response = self.client.get(reverse('api_v1_me'))
        self.assertEqual(response.status_code, 401)

    def test_session_only(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('api_v1_me'))
        self.assertEqual(response.status_code, 401)

    def test_me(self):
        response = self.api('get', reverse('api_v1_me'))
        self.assertEqual(response.status_code, 200)
        data = response.json()['data']
        self.assertEqual(data['username'], 'teacher')
        self.assertEqual([org['slug'] for org in data['organizations']], ['class1'])
        self.assertEqual(data['organizations'][0]['prefix'], 'class1_')

    def test_non_superuser_token_rejected(self):
        token = self.student.profile.generate_api_token()
        response = self.api('get', reverse('api_v1_me'), token=token)
        self.assertEqual(response.status_code, 401)


class APIv1ProblemImportTest(APIv1TestMixin, TestCase):
    def test_import_creates_hidden_problem(self):
        with patch('judge.services.problems.on_new_problem'):
            response = self.import_bundle()
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()['data']
        self.assertEqual(data['cases'], 6)
        self.assertEqual(data['warnings'], [])

        problem = Problem.objects.get(code='class1_sum')
        self.assertFalse(problem.is_public)
        self.assertTrue(problem.is_organization_private)
        self.assertEqual(problem.organization, self.org)
        self.assertIn(self.admin.profile, problem.authors.all())
        self.assertEqual(list(problem.tags.values_list('name', flat=True)), ['math'])
        self.assertFalse(Solution.objects.get(problem=problem).is_public)
        self.assertEqual(ProblemData.objects.get(problem=problem).checker, 'standard')
        self.assertEqual(list(ProblemTestCase.objects.filter(dataset=problem).order_by('order')
                              .values_list('type', flat=True)), ['C', 'S', 'C', 'C', 'E', 'C'])
        self.assertTrue(ProblemData.objects.get(problem=problem).has_yml())

    def test_dry_run_creates_nothing(self):
        response = self.import_bundle(dry_run='true')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['data']['dry_run'])
        self.assertFalse(Problem.objects.filter(code='class1_sum').exists())

    def test_existing_code_conflicts(self):
        with patch('judge.services.problems.on_new_problem'):
            self.import_bundle()
        response = self.import_bundle()
        self.assertEqual(response.status_code, 409)

    def test_update_replaces(self):
        with patch('judge.services.problems.on_new_problem'):
            self.import_bundle()
        response = self.import_bundle(update='true')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()['data']['created'])
        self.assertEqual(ProblemTestCase.objects.filter(dataset__code='class1_sum').count(), 6)

    def test_wrong_prefix(self):
        response = self.import_bundle(code='other_sum')
        self.assertEqual(response.status_code, 400)
        self.assertIn('problem.yml:code', response.json()['error']['fields'])

    def test_invalid_bundle(self):
        self.codes.append('class1_bad')
        data = {'bundle': make_bundle('class1_bad', yml='format: 2\n')}
        response = self.api('post', reverse('api_v1_problem_import', args=['class1']), data, multipart=True)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error']['code'], 'invalid_bundle')

    def test_unknown_organization(self):
        response = self.api('post', reverse('api_v1_problem_import', args=['nope']),
                            {'bundle': make_bundle('nope_a')}, multipart=True)
        self.assertEqual(response.status_code, 404)


class APIv1SubmissionTest(APIv1TestMixin, TestCase):
    def setUp(self):
        super().setUp()
        with patch('judge.services.problems.on_new_problem'):
            self.import_bundle()
        self.problem = Problem.objects.get(code='class1_sum')
        judge = Judge.objects.create(name='judge1', auth_key='x', online=True,
                                     storages=[self.problem.effective_storage])
        judge.runtimes.add(Language.objects.get(key='CPP17'))

    @patch.object(Submission, 'judge')
    def test_submit_and_read(self, judge_mock):
        response = self.api('post', reverse('api_v1_submission_create', args=['class1_sum']),
                            {'language': 'CPP17', 'source': 'int main() {}'})
        self.assertEqual(response.status_code, 201, response.content)
        judge_mock.assert_called_once()
        submission_id = response.json()['data']['id']

        response = self.api('get', reverse('api_v1_submission_detail', args=[submission_id]))
        self.assertEqual(response.status_code, 200)
        data = response.json()['data']
        self.assertEqual(data['problem'], 'class1_sum')
        self.assertEqual(data['language'], 'CPP17')
        self.assertEqual(data['cases'], [])

    def test_unknown_language(self):
        response = self.api('post', reverse('api_v1_submission_create', args=['class1_sum']),
                            {'language': 'NOPE', 'source': 'x'})
        self.assertEqual(response.status_code, 400)

    def test_missing_problem(self):
        response = self.api('post', reverse('api_v1_submission_create', args=['class1_none']),
                            {'language': 'CPP17', 'source': 'x'})
        self.assertEqual(response.status_code, 404)

    def test_problem_detail(self):
        response = self.api('get', reverse('api_v1_problem_detail', args=['class1_sum']))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['languages'], ['CPP17'])


class APIv1ContestTest(APIv1TestMixin, TestCase):
    def setUp(self):
        super().setUp()
        with patch('judge.services.problems.on_new_problem'):
            self.import_bundle('class1_sum')
            self.import_bundle('class1_mul')
        self.now = timezone.now()

    def create(self, **fields):
        body = {
            'key': 'class1_week1',
            'name': 'Week 1',
            'start_time': (self.now - timedelta(minutes=1)).isoformat(),
            'end_time': (self.now + timedelta(days=1)).isoformat(),
            'problems': [{'code': 'class1_sum', 'points': 100, 'order': 1}],
        }
        body.update(fields)
        with patch('judge.services.contests.on_new_contest'):
            return self.api('post', reverse('api_v1_contest_create', args=['class1']), body)

    def test_create_hidden_contest(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.content)
        contest = Contest.objects.get(key='class1_week1')
        self.assertFalse(contest.is_visible)
        self.assertTrue(contest.is_organization_private)
        self.assertEqual(contest.organization, self.org)
        self.assertEqual([p['code'] for p in response.json()['data']['problems']], ['class1_sum'])

    def test_wrong_key_prefix(self):
        response = self.create(key='week1')
        self.assertEqual(response.status_code, 400)
        self.assertIn('key', response.json()['error']['fields'])

    def test_unknown_problem(self):
        response = self.create(problems=[{'code': 'class1_none', 'points': 1, 'order': 1}])
        self.assertEqual(response.status_code, 400)
        self.assertIn('problems[0].code', response.json()['error']['fields'])

    def test_naive_time_rejected(self):
        response = self.create(start_time='2026-12-14T08:00:00')
        self.assertEqual(response.status_code, 400)
        self.assertIn('start_time', response.json()['error']['fields'])

    def test_dry_run(self):
        response = self.create(dry_run=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(Contest.objects.filter(key='class1_week1').exists())

    def test_add_problem_publish_and_join(self):
        self.create()
        url = reverse('api_v1_contest_detail', args=['class1_week1'])
        response = self.api('patch', url, {
            'add_problems': [{'code': 'class1_mul', 'points': 100, 'order': 2}],
            'is_visible': True,
        })
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        self.assertTrue(data['is_visible'])
        self.assertEqual([p['code'] for p in data['problems']], ['class1_sum', 'class1_mul'])

        contest = Contest.objects.get(key='class1_week1')
        self.assertTrue(contest.is_accessible_by(self.student))
        self.assertFalse(contest.is_accessible_by(self.outsider))

        # A member joins the published contest and can then open the hidden problem.
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(reverse('contest_join', args=['class1_week1'])).status_code, 302)
        self.student.profile.refresh_from_db()
        problem = Problem.objects.get(code='class1_mul')
        self.assertTrue(problem.is_accessible_by(self.student))

        # After leaving, the hidden problem closes again.
        self.client.post(reverse('contest_leave', args=['class1_week1']))
        self.student.profile.refresh_from_db()
        self.assertFalse(Problem.objects.get(code='class1_mul').is_accessible_by(self.student))
        self.assertTrue(ContestParticipation.objects.filter(contest=contest, user=self.student.profile).exists())

    def test_remove_from_started_contest_refused(self):
        self.create()
        response = self.api('patch', reverse('api_v1_contest_detail', args=['class1_week1']),
                            {'remove_problems': ['class1_sum']})
        self.assertEqual(response.status_code, 409)

    def test_remove_before_start(self):
        self.create(start_time=(self.now + timedelta(hours=1)).isoformat(),
                    problems=[{'code': 'class1_sum', 'points': 100, 'order': 1},
                              {'code': 'class1_mul', 'points': 100, 'order': 2}])
        response = self.api('patch', reverse('api_v1_contest_detail', args=['class1_week1']),
                            {'remove_problems': ['class1_sum']})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([p['code'] for p in response.json()['data']['problems']], ['class1_mul'])

    def test_add_duplicate_problem(self):
        self.create()
        response = self.api('patch', reverse('api_v1_contest_detail', args=['class1_week1']),
                            {'add_problems': [{'code': 'class1_sum', 'points': 1, 'order': 3}]})
        self.assertEqual(response.status_code, 400)

    def test_string_boolean_refused(self):
        self.create()
        response = self.api('patch', reverse('api_v1_contest_detail', args=['class1_week1']), {'is_visible': 'false'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('is_visible', response.json()['error']['fields'])
        self.assertFalse(Contest.objects.get(key='class1_week1').is_visible)
        self.assertEqual(self.create(key='class1_week2', is_private='no').status_code, 400)

    def test_get_contest(self):
        self.create()
        response = self.api('get', reverse('api_v1_contest_detail', args=['class1_week1']))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['key'], 'class1_week1')
