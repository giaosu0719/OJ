from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from judge.models import Organization
from judge.models.tests.util import create_organization, create_user
from judge.services.organizations import parse_usernames, remove_members


def org_form_data(name, slug, **extra):
    data = {
        'name': name,
        'slug': slug,
        'about': 'About %s' % name,
        'paid_credit': 0,
        'monthly_free_credit_limit': 0,
    }
    data.update(extra)
    return data


class OrganizationCreateEditTest(TestCase):
    def setUp(self):
        self.admin = create_user(username='org_admin')
        self.team = create_organization(name='Team', slug='team', admins=('org_admin',))

    def tearDown(self):
        Group.objects.filter(name=settings.GROUP_PERMISSION_FOR_ORG_ADMIN).delete()

    def remove_group(self):
        Group.objects.filter(name=settings.GROUP_PERMISSION_FOR_ORG_ADMIN).delete()

    def test_create_as_non_org_admin_without_group(self):
        self.remove_group()
        creator = create_user(username='creator', user_permissions=('add_organization',))
        self.client.force_login(creator)

        response = self.client.post(reverse('organization_create'), org_form_data('New Org', 'new-org'))

        self.assertEqual(response.status_code, 302)
        org = Organization.objects.get(slug='new-org')
        self.assertIn(creator.profile, org.admins.all())
        self.assertIn(creator.profile, org.members.all())

    def test_create_as_superuser_with_admins(self):
        self.remove_group()
        root = create_user(username='root', is_superuser=True)
        self.client.force_login(root)

        data = org_form_data('Picked', 'picked', admins=[self.admin.profile.id])
        response = self.client.post(reverse('organization_create'), data)

        self.assertEqual(response.status_code, 302)
        org = Organization.objects.get(slug='picked')
        self.assertEqual(list(org.admins.all()), [self.admin.profile])

    def test_create_with_group_present_adds_admins_to_group(self):
        group, _ = Group.objects.get_or_create(name=settings.GROUP_PERMISSION_FOR_ORG_ADMIN)
        root = create_user(username='root2', is_superuser=True)
        self.client.force_login(root)

        data = org_form_data('Grouped', 'grouped', admins=[self.admin.profile.id])
        response = self.client.post(reverse('organization_create'), data)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.admin.groups.filter(pk=group.pk).exists())

    def test_edit_without_group(self):
        self.remove_group()
        self.client.force_login(self.admin)

        response = self.client.post(reverse('edit_organization', args=['team']),
                                    org_form_data('Team Renamed', 'team'))

        self.assertEqual(response.status_code, 302)
        self.team.refresh_from_db()
        self.assertEqual(self.team.name, 'Team Renamed')


class OrganizationAddMembersTest(TestCase):
    def setUp(self):
        self.admin = create_user(username='org_admin')
        self.team = create_organization(name='Team', slug='team', admins=('org_admin',))
        self.alice = create_user(username='alice')
        self.bob = create_user(username='bob')
        self.client.force_login(self.admin)

    def post_members(self, text):
        response = self.client.post(reverse('organization_members_add', args=['team']), {'usernames': text})
        self.assertEqual(response.status_code, 302)
        return [str(message) for message in get_messages(response.wsgi_request)]

    def test_add_existing_users_and_report_unknown(self):
        messages = self.post_members('alice, bob\nghost')

        self.assertIn(self.alice.profile, self.team.members.all())
        self.assertIn(self.bob.profile, self.team.members.all())
        self.assertIn('Added 2 users.', messages)
        self.assertTrue(any('ghost' in message for message in messages))

    def test_already_member_is_reported(self):
        messages = self.post_members('org_admin alice')

        self.assertIn(self.alice.profile, self.team.members.all())
        self.assertTrue(any('org_admin' in message for message in messages))
        self.assertIn('Added 1 user.', messages)

    def test_slots_exceeded_adds_nothing(self):
        self.team.slots = self.team.members.count() + 1
        self.team.save()

        messages = self.post_members('alice bob')

        self.assertFalse(self.team.members.filter(pk__in=[self.alice.profile.pk, self.bob.profile.pk]).exists())
        self.assertTrue(any('1 more member' in message and 'Nothing was added' in message for message in messages))

    def test_open_organization_limit_skips_user(self):
        self.team.is_open = True
        self.team.save()
        busy = create_user(username='busy')
        for i in range(settings.DMOJ_USER_MAX_ORGANIZATION_COUNT):
            other = create_organization(name='Open %d' % i, slug='open-%d' % i, is_open=True)
            busy.profile.organizations.add(other)

        messages = self.post_members('busy alice')

        self.assertFalse(self.team.members.filter(pk=busy.profile.pk).exists())
        self.assertIn(self.alice.profile, self.team.members.all())
        self.assertTrue(any('busy' in message for message in messages))

    def test_empty_input_adds_nothing(self):
        messages = self.post_members('  ,\n ')

        self.assertEqual(self.team.members.filter(pk=self.alice.profile.pk).count(), 0)
        self.assertTrue(any('at least one username' in message for message in messages))

    def test_plain_member_cannot_add(self):
        member = create_user(username='member')
        self.team.members.add(member.profile)
        self.client.force_login(member)

        response = self.client.post(reverse('organization_members_add', args=['team']), {'usernames': 'alice'})

        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.team.members.filter(pk=self.alice.profile.pk).exists())

    def test_users_page_shows_form_only_to_admin(self):
        url = reverse('organization_users', args=['team'])
        add_url = reverse('organization_members_add', args=['team'])

        response = self.client.get(url)
        self.assertContains(response, 'name="usernames"')
        self.assertContains(response, add_url)

        member = create_user(username='member')
        self.team.members.add(member.profile)
        self.client.force_login(member)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="usernames"')


class OrganizationMembershipServiceTest(TestCase):
    def setUp(self):
        self.admin = create_user(username='org_admin')
        self.team = create_organization(name='Team', slug='team', admins=('org_admin',))
        self.member = create_user(username='member')
        self.team.members.add(self.member.profile)

    def test_remove_members_refuses_admins(self):
        result = remove_members(self.team, ['org_admin', 'member', 'nobody'])

        self.assertEqual(result.admins, ['org_admin'])
        self.assertEqual(result.removed, ['member'])
        self.assertEqual(result.not_found, ['nobody'])
        self.assertIn(self.admin.profile, self.team.members.all())
        self.assertNotIn(self.member.profile, self.team.members.all())

    def test_parse_usernames(self):
        self.assertEqual(parse_usernames('a, b\nc  a'), ['a', 'b', 'c'])
        self.assertEqual(parse_usernames(''), [])
        self.assertEqual(parse_usernames(None), [])
