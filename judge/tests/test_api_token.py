from django.test import TestCase
from django.urls import reverse

from judge.models import Profile
from judge.models.tests.util import create_organization, create_user


class APITokenAdminOnlyTestCase(TestCase):
    def setUp(self):
        self.normal_user = create_user(username='normal', is_superuser=False)
        self.normal_profile = Profile.objects.get(user=self.normal_user)
        self.admin_user = create_user(username='admin', is_superuser=True)
        self.admin_profile = Profile.objects.get(user=self.admin_user)

    def test_normal_user_cannot_generate_token(self):
        self.client.force_login(self.normal_user)
        response = self.client.post(reverse('generate_api_token'))

        self.assertEqual(response.status_code, 403)
        self.assertIn('error', response.json())
        self.normal_profile.refresh_from_db()
        self.assertIsNone(self.normal_profile.api_token)

    def test_superuser_can_generate_token_and_use_it(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('generate_api_token'))

        self.assertEqual(response.status_code, 200)
        token = response.json()['data']['token']

        self.client.logout()
        response = self.client.get(reverse('home'), HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertNotEqual(response.status_code, 401)

    def test_normal_user_with_existing_token_is_rejected(self):
        token = self.normal_profile.generate_api_token()

        response = self.client.get(reverse('home'), HTTP_AUTHORIZATION=f'Bearer {token}')

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Bearer realm="API"')

    def test_token_stops_working_after_losing_superuser(self):
        self.client.force_login(self.admin_user)
        token = self.client.post(reverse('generate_api_token')).json()['data']['token']
        self.client.logout()

        response = self.client.get(reverse('home'), HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertNotEqual(response.status_code, 401)

        self.admin_user.is_superuser = False
        self.admin_user.save()

        response = self.client.get(reverse('home'), HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(response.status_code, 401)

    def test_normal_user_can_remove_token(self):
        self.normal_profile.generate_api_token()
        self.client.force_login(self.normal_user)

        response = self.client.post(reverse('remove_api_token'))

        self.assertEqual(response.status_code, 200)
        self.normal_profile.refresh_from_db()
        self.assertIsNone(self.normal_profile.api_token)


class APITokenOrganizationAdminTestCase(TestCase):
    def setUp(self):
        self.org_admin = create_user(username='orgadmin', is_staff=True)
        create_organization(name='class1', admins=('orgadmin',))
        self.profile = Profile.objects.get(user=self.org_admin)

    def test_organization_admin_cannot_generate_token(self):
        self.client.force_login(self.org_admin)
        response = self.client.post(reverse('generate_api_token'))

        self.assertEqual(response.status_code, 403)
        self.assertIn('error', response.json())
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.api_token)

    def test_organization_admin_token_rejected(self):
        # Even a token stored by other means (for example an old one) is refused on every API path.
        token = self.profile.generate_api_token()
        response = self.client.get(reverse('home'), HTTP_AUTHORIZATION=f'Bearer {token}')

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Bearer realm="API"')
