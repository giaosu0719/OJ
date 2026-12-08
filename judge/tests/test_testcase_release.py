import datetime
from unittest import mock

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import Judge, Language, Problem, ProblemData, Profile, Submission
from judge.models.tests.util import CommonDataMixin, create_problem, create_user
from judge.utils.problem_data_storage import StorageManager
from judge.views.problem_data import ProblemDataForm

UTC = datetime.timezone.utc


class ProblemDataReleaseModelTestCase(TestCase):
    def setUp(self):
        self.problem = create_problem(code='release_model')
        self.data = ProblemData.objects.create(problem=self.problem)
        self.now = timezone.now()

    def test_no_schedule_is_released(self):
        self.assertTrue(self.data.is_testcase_released())

    def test_future_schedule_is_not_released(self):
        self.data.testcase_release_time = self.now + datetime.timedelta(hours=1)
        self.assertFalse(self.data.is_testcase_released(now=self.now))

    def test_past_schedule_is_released(self):
        self.data.testcase_release_time = self.now - datetime.timedelta(seconds=1)
        self.assertTrue(self.data.is_testcase_released(now=self.now))

    def test_release_exactly_at_scheduled_time(self):
        self.data.testcase_release_time = self.now
        self.assertTrue(self.data.is_testcase_released(now=self.now))


class ProblemPendingReleaseTestCase(CommonDataMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.users['author'] = create_user(username='release_author', user_permissions=('edit_own_problem',))
        cls.problem = create_problem(code='release_pending', is_public=True, authors=('release_author',))

    def fresh(self):
        # Fresh instance so the cached `data_files` relation is not reused between assertions.
        return Problem.objects.get(pk=self.problem.pk)

    def set_release(self, value):
        ProblemData.objects.update_or_create(problem=self.problem, defaults={'testcase_release_time': value})

    def test_problem_without_data_is_not_locked(self):
        self.assertIsNone(self.fresh().pending_testcase_release_time)
        self.assertFalse(self.fresh().is_testcase_locked_for(self.users['normal']))

    def test_problem_without_schedule_is_not_locked(self):
        self.set_release(None)
        self.assertIsNone(self.fresh().pending_testcase_release_time)
        self.assertFalse(self.fresh().is_testcase_locked_for(self.users['normal']))

    def test_before_release(self):
        release = timezone.now() + datetime.timedelta(hours=2)
        self.set_release(release)
        self.assertEqual(self.fresh().pending_testcase_release_time, release)
        self.assertTrue(self.fresh().is_testcase_locked_for(self.users['normal']))
        self.assertTrue(self.fresh().is_testcase_locked_for(self.users['anonymous']))
        # Editors can always submit, so they can check the data before it opens.
        self.assertFalse(self.fresh().is_testcase_locked_for(self.users['author']))
        self.assertFalse(self.fresh().is_testcase_locked_for(self.users['superuser']))

    def test_after_release(self):
        self.set_release(timezone.now() - datetime.timedelta(minutes=1))
        self.assertIsNone(self.fresh().pending_testcase_release_time)
        self.assertFalse(self.fresh().is_testcase_locked_for(self.users['normal']))


class ReleaseTimeFormTimezoneTestCase(TestCase):
    def test_input_is_interpreted_in_the_users_timezone(self):
        field = ProblemDataForm().fields['testcase_release_time']
        with timezone.override('Asia/Ho_Chi_Minh'):
            value = field.clean('2026-12-09 07:00:00')
        # 07:00 in Vietnam (UTC+7) is 00:00 UTC.
        self.assertEqual(value, datetime.datetime(2026, 12, 9, 0, 0, tzinfo=UTC))

    def test_blank_means_no_schedule(self):
        self.assertIsNone(ProblemDataForm().fields['testcase_release_time'].clean(''))


@mock.patch.object(Submission, 'judge')
class ReleaseSubmissionViewTestCase(TestCase):
    fixtures = ['language_all.json']

    @classmethod
    def setUpTestData(cls):
        cls.language = Language.objects.get(key='PY3')
        judge = Judge.objects.create(name='release-judge', auth_key='key', online=True,
                                     storages=[StorageManager.get_instance().default_name])
        judge.runtimes.add(cls.language)

        cls.student = create_user(username='release_student')
        cls.teacher = create_user(username='release_teacher', user_permissions=('edit_own_problem',))
        for user in (cls.student, cls.teacher):
            user.set_password('password')
            user.save()
            Profile.objects.filter(user=user).update(timezone='Asia/Ho_Chi_Minh')

        cls.problem = create_problem(code='release_view', is_public=True, authors=('release_teacher',),
                                     allowed_languages=('PY3',))
        cls.data = ProblemData.objects.create(problem=cls.problem)

    def set_release(self, value):
        ProblemData.objects.filter(pk=self.data.pk).update(testcase_release_time=value)

    def client_for(self, user):
        client = Client()
        client.login(username=user.username, password='password')
        return client

    def submit(self, user):
        return self.client_for(user).post(reverse('problem_submit', args=[self.problem.code]), {
            'source': 'print(1)',
            'language': self.language.id,
            'judge': '',
        })

    def test_no_schedule_submission_is_judged(self, judge):
        response = self.submit(self.student)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Submission.objects.filter(problem=self.problem, user__user=self.student).count(), 1)
        judge.assert_called_once()

    def test_before_release_student_is_blocked(self, judge):
        self.set_release(timezone.now() + datetime.timedelta(hours=3))
        response = self.submit(self.student)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Submission.objects.filter(problem=self.problem).exists())
        judge.assert_not_called()

    def test_before_release_teacher_can_submit(self, judge):
        self.set_release(timezone.now() + datetime.timedelta(hours=3))
        response = self.submit(self.teacher)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Submission.objects.filter(problem=self.problem, user__user=self.teacher).count(), 1)
        judge.assert_called_once()

    def test_after_release_student_is_judged(self, judge):
        self.set_release(timezone.now() - datetime.timedelta(seconds=5))
        response = self.submit(self.student)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Submission.objects.filter(problem=self.problem, user__user=self.student).count(), 1)
        judge.assert_called_once()

    @mock.patch.object(ProblemData, 'has_yml', return_value=True)
    def test_submit_page_shows_countdown_in_local_time(self, has_yml, judge):
        # 00:00 UTC is 07:00 in Vietnam: the page must show the user's local time, not UTC.
        release = (timezone.now() + datetime.timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
        self.set_release(release)
        local = release.astimezone(datetime.timezone(datetime.timedelta(hours=7)))
        expected = local.strftime('07:00:00 %d/%m/%Y')

        content = self.client_for(self.student).get(reverse('problem_submit', args=[self.problem.code])) \
            .content.decode()
        self.assertIn('testcase-release-notice', content)
        self.assertIn('time-remaining', content)
        self.assertIn(expected, content)
        self.assertNotIn('class="submit-bar"', content)

        content = self.client_for(self.teacher).get(reverse('problem_submit', args=[self.problem.code])) \
            .content.decode()
        self.assertIn('testcase-release-notice', content)
        self.assertIn('class="submit-bar"', content)

    @mock.patch.object(ProblemData, 'has_yml', return_value=True)
    def test_submit_page_without_schedule_has_no_notice(self, has_yml, judge):
        content = self.client_for(self.student).get(reverse('problem_submit', args=[self.problem.code])) \
            .content.decode()
        self.assertNotIn('testcase-release-notice', content)
        self.assertIn('class="submit-bar"', content)
