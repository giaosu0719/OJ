from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import Contest, ProblemData
from judge.models.tests.util import create_problem, create_user
from judge.tests.test_api_v1 import APIv1TestMixin


class APIv1V2TestMixin(APIv1TestMixin):
    def create_contest(self, key, **fields):
        now = timezone.now()
        body = {
            'key': key,
            'name': key,
            'start_time': (now - timedelta(minutes=1)).isoformat(),
            'end_time': (now + timedelta(days=1)).isoformat(),
            'problems': [{'code': 'class1_sum', 'points': 100, 'order': 1}],
        }
        body.update(fields)
        with patch('judge.services.contests.on_new_contest'):
            response = self.api('post', reverse('api_v1_contest_create', args=['class1']), body)
        self.assertEqual(response.status_code, 201, response.content)
        return response

    def import_local(self, code='class1_sum'):
        with patch('judge.services.problems.on_new_problem'):
            self.import_bundle(code)


class APIv1ContestUpdateAliasTest(APIv1V2TestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.import_local('class1_sum')
        self.import_local('class1_mul')
        self.create_contest('class1_week1')
        self.create_contest('class1_week2')

    def test_post_update_matches_patch(self):
        body = {'name': 'Renamed', 'add_problems': [{'code': 'class1_mul', 'points': 50, 'order': 2}]}
        posted = self.api('post', reverse('api_v1_contest_update', args=['class1_week1']), body)
        patched = self.api('patch', reverse('api_v1_contest_detail', args=['class1_week2']), body)
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(patched.status_code, 200, patched.content)

        posted_data = posted.json()['data']
        patched_data = patched.json()['data']
        self.assertEqual(posted_data['name'], 'Renamed')
        self.assertEqual([p['code'] for p in posted_data['problems']], ['class1_sum', 'class1_mul'])
        for key in ('key', 'url', 'start_time', 'end_time'):
            posted_data.pop(key)
            patched_data.pop(key)
        self.assertEqual(posted_data, patched_data)

    def test_post_update_unknown_contest(self):
        response = self.api('post', reverse('api_v1_contest_update', args=['class1_none']), {'name': 'x'})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['error']['code'], 'not_found')

    def test_patch_still_works(self):
        response = self.api('patch', reverse('api_v1_contest_detail', args=['class1_week1']), {'is_visible': True})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['data']['is_visible'])
        self.assertTrue(Contest.objects.get(key='class1_week1').is_visible)

    def test_api_version(self):
        response = self.api('get', reverse('api_v1_me'))
        self.assertEqual(response.json()['api_version'], '1.1')


class APIv1MembersTest(APIv1V2TestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.new_user = create_user(username='newbie')
        self.members_url = reverse('api_v1_org_members', args=['class1'])
        self.remove_url = reverse('api_v1_org_members_remove', args=['class1'])

    def test_no_token(self):
        response = self.client.get(self.members_url)
        self.assertEqual(response.status_code, 401)

    def test_list_members(self):
        response = self.api('get', self.members_url)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['api_version'], '1.1')
        members = response.json()['data']
        self.assertEqual(members, [
            {'username': 'student', 'is_admin': False},
            {'username': 'teacher', 'is_admin': True},
        ])

    def test_add_members(self):
        response = self.api('post', self.members_url, {'usernames': ['newbie', 'student', 'ghost']})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        self.assertEqual(data['added'], ['newbie'])
        self.assertEqual(data['already_members'], ['student'])
        self.assertEqual(data['not_found'], ['ghost'])
        self.assertEqual(data['over_org_limit'], [])
        self.assertFalse(data['dry_run'])
        self.assertIn(self.org, self.new_user.profile.organizations.all())

    def test_dry_run_adds_nothing(self):
        response = self.api('post', self.members_url, {'usernames': ['newbie'], 'dry_run': True})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        self.assertTrue(data['dry_run'])
        self.assertEqual(data['added'], ['newbie'])
        self.assertNotIn(self.org, self.new_user.profile.organizations.all())

    def test_slots_exceeded_adds_nothing(self):
        self.org.slots = 3  # two members already, so one more fits
        self.org.save()
        response = self.api('post', self.members_url, {'usernames': ['newbie', 'outsider']})
        self.assertEqual(response.status_code, 400, response.content)
        error = response.json()['error']
        self.assertEqual(error['code'], 'slots_exceeded')
        self.assertIn('1', error['message'])
        self.assertNotIn(self.org, self.new_user.profile.organizations.all())
        self.assertNotIn(self.org, self.outsider.profile.organizations.all())

    def test_invalid_body(self):
        for body in ({}, {'usernames': 'newbie'}, {'usernames': ['']}, {'usernames': [1]},
                     {'usernames': ['newbie'], 'dry_run': 'yes'}):
            response = self.api('post', self.members_url, body)
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.json()['error']['code'], 'invalid_members', body)

    def test_remove_members_refuses_admins(self):
        response = self.api('post', self.remove_url, {'usernames': ['student', 'teacher', 'outsider', 'ghost']})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        self.assertEqual(data['removed'], ['student'])
        self.assertEqual(data['admins'], ['teacher'])
        self.assertEqual(data['not_members'], ['outsider'])
        self.assertEqual(data['not_found'], ['ghost'])
        self.assertNotIn(self.org, self.student.profile.organizations.all())
        self.assertIn(self.admin.profile, self.org.admins.all())

    def test_remove_invalid_body(self):
        response = self.api('post', self.remove_url, {'usernames': None})
        self.assertEqual(response.status_code, 400)

    def test_unknown_organization(self):
        response = self.api('get', reverse('api_v1_org_members', args=['nope']))
        self.assertEqual(response.status_code, 404)


class APIv1ProblemKindTest(APIv1V2TestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.import_local('class1_sum')

    def detail(self, code):
        response = self.api('get', reverse('api_v1_problem_detail', args=[code]))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['api_version'], '1.1')
        return response.json()['data']

    def test_local_standard(self):
        data = self.detail('class1_sum')
        self.assertEqual(data['kind'], 'local')
        self.assertEqual(data['checker'], 'standard')
        self.assertFalse(data['interactive'])
        self.assertEqual(data['remote_judge'], '')
        self.assertEqual(data['remote_code'], '')

    def test_bridged_checker(self):
        ProblemData.objects.filter(problem__code='class1_sum').update(
            checker='bridged',
            checker_args='{"files": "checker.cpp", "lang": "CPP20", "type": "testlib"}',
        )
        data = self.detail('class1_sum')
        self.assertEqual(data['kind'], 'local')
        self.assertEqual(data['checker'], {'type': 'testlib', 'file': 'checker.cpp'})

    def test_bad_checker_args(self):
        ProblemData.objects.filter(problem__code='class1_sum').update(checker='bridged', checker_args='{nope')
        self.assertEqual(self.detail('class1_sum')['checker'], {'type': None, 'file': None})

    def test_interactive(self):
        ProblemData.objects.filter(problem__code='class1_sum').update(grader='interactive')
        data = self.detail('class1_sum')
        self.assertEqual(data['kind'], 'interactive')
        self.assertTrue(data['interactive'])

    def test_remote(self):
        create_problem(code='class1_remote', name='Remote', organization=self.org, is_organization_private=True,
                       remote_judge='codeforces', remote_code='1234A')
        data = self.detail('class1_remote')
        self.assertEqual(data['kind'], 'remote')
        self.assertEqual(data['remote_judge'], 'codeforces')
        self.assertEqual(data['remote_code'], '1234A')
        self.assertIsNone(data['checker'])

    def test_without_problem_data(self):
        create_problem(code='class1_plain', name='Plain', organization=self.org, is_organization_private=True)
        self.assertFalse(ProblemData.objects.filter(problem__code='class1_plain').exists())
        data = self.detail('class1_plain')
        self.assertEqual(data['kind'], 'local')
        self.assertIsNone(data['checker'])
        self.assertFalse(data['interactive'])
