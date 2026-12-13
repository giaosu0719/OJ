"""Organization membership and admin bookkeeping, shared by the site views and the API."""
import logging
import re
from dataclasses import dataclass, field
from typing import List

from django.conf import settings
from django.contrib.auth.models import Group
from django.db import transaction

from judge.models import Profile

logger = logging.getLogger('judge.organization')

USERNAME_SEPARATORS = re.compile(r'[\s,;]+')


def parse_usernames(text):
    """Split pasted text (spaces, commas, semicolons or new lines) into usernames, in order, without duplicates."""
    seen = []
    for name in USERNAME_SEPARATORS.split(text or ''):
        if name and name not in seen:
            seen.append(name)
    return seen


def can_manage_members(user, organization):
    """Whether `user` may add or remove members: an admin of the organization, or `judge.edit_all_organization`."""
    if not user.is_authenticated:
        return False
    return organization.is_admin(user.profile) or user.has_perm('judge.edit_all_organization')


def add_admin_to_group(organization):
    """Put every admin of `organization` in the `GROUP_PERMISSION_FOR_ORG_ADMIN` group.

    A missing group is skipped with a warning: admins then get no permissions from it, which is a site
    configuration choice, not an error of the page that saved the organization.
    """
    group = Group.objects.filter(name=settings.GROUP_PERMISSION_FOR_ORG_ADMIN).first()
    if group is None:
        logger.warning('Group %r does not exist; organization admins of %s were not added to it',
                       settings.GROUP_PERMISSION_FOR_ORG_ADMIN, organization.slug)
        return
    for admin in organization.admins.select_related('user'):
        admin.user.groups.add(group)


class SlotsExceeded(Exception):
    """Adding the members would go over `Organization.slots`; nothing was added."""

    def __init__(self, can_add, to_add):
        super().__init__(can_add, to_add)
        self.can_add = can_add
        self.to_add = to_add


@dataclass
class MemberAddResult:
    added: List[str] = field(default_factory=list)
    already_members: List[str] = field(default_factory=list)
    not_found: List[str] = field(default_factory=list)
    over_org_limit: List[str] = field(default_factory=list)


@dataclass
class MemberRemoveResult:
    removed: List[str] = field(default_factory=list)
    not_members: List[str] = field(default_factory=list)
    admins: List[str] = field(default_factory=list)
    not_found: List[str] = field(default_factory=list)


def _profiles_by_username(usernames):
    profiles = Profile.objects.filter(user__username__in=usernames).select_related('user')
    return {profile.user.username: profile for profile in profiles}


def add_members(organization, usernames, dry_run=False):
    """Add existing users to `organization`. The caller checks `can_manage_members`.

    Mirrors the site's rules: `Organization.slots` is checked for the whole batch (all or nothing, as on the
    join request page), and for open organizations a user already in `DMOJ_USER_MAX_ORGANIZATION_COUNT` open
    organizations is skipped, as when joining. Raises `SlotsExceeded`.
    """
    result = MemberAddResult()
    profiles = _profiles_by_username(usernames)
    member_ids = set(organization.members.values_list('id', flat=True))
    max_orgs = settings.DMOJ_USER_MAX_ORGANIZATION_COUNT

    to_add = []
    for name in usernames:
        profile = profiles.get(name)
        if profile is None:
            result.not_found.append(name)
        elif profile.id in member_ids:
            result.already_members.append(name)
        elif organization.is_open and profile.organizations.filter(is_open=True).count() >= max_orgs:
            result.over_org_limit.append(name)
        else:
            to_add.append(profile)

    if organization.slots is not None:
        can_add = max(organization.slots - len(member_ids), 0)
        if len(to_add) > can_add:
            raise SlotsExceeded(can_add, len(to_add))

    result.added = [profile.user.username for profile in to_add]
    if not dry_run:
        with transaction.atomic():
            for profile in to_add:
                profile.organizations.add(organization)
    return result


def remove_members(organization, usernames):
    """Remove users from `organization`. Admins are never removed, as with the kick button."""
    result = MemberRemoveResult()
    profiles = _profiles_by_username(usernames)
    member_ids = set(organization.members.values_list('id', flat=True))
    admin_ids = set(organization.admins.values_list('id', flat=True))

    with transaction.atomic():
        for name in usernames:
            profile = profiles.get(name)
            if profile is None:
                result.not_found.append(name)
            elif profile.id not in member_ids:
                result.not_members.append(name)
            elif profile.id in admin_ids:
                result.admins.append(name)
            else:
                profile.organizations.remove(organization)
                result.removed.append(name)
    return result
