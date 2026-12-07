import random
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from judge.models import RemoteAccount
from judge.remote_judge.base import FetchError
from judge.remote_judge.constants import VERIFY_WINDOW
from judge.remote_judge.registry import REMOTE_JUDGE_CHOICES, is_paused
from judge.tasks import remote_judge_refresh_ratings

VERIFY_THROTTLE_SECONDS = 30
HANDLE_MAX_LENGTH = 100
REMOTE_RESULT_DONE = 'DONE'
REMOTE_RESULT_CE = 'CE'


def _site(key):
    from judge.remote_judge.registry import get_remote_judge
    return get_remote_judge(key)


def _sites_context(profile):
    accounts = {account.judge: account for account in RemoteAccount.objects.filter(user=profile)}
    blocks = []
    for key, name in REMOTE_JUDGE_CHOICES:
        site = _site(key)
        account = accounts.get(key)
        problem_url = None
        if account is not None and not account.is_verified and account.verify_code:
            problem_url = site.problem_url(account.verify_code)
        blocks.append({
            'key': key,
            'name': name,
            'site': site,
            'account': account,
            'problem_url': problem_url,
        })
    return blocks


def _start(request, profile, judge):
    handle = request.POST.get('handle', '').strip()
    if not handle or len(handle) > HANDLE_MAX_LENGTH:
        messages.error(request, _('Enter a handle of 1 to %d characters.') % HANDLE_MAX_LENGTH)
        return
    account = RemoteAccount.objects.filter(user=profile, judge=judge).first()
    if account is not None and account.is_verified:
        messages.error(request, _('Unlink this account before changing the handle.'))
        return
    if account is None:
        account = RemoteAccount(user=profile, judge=judge)
    account.handle = handle
    account.verified_at = None
    account.verify_started_at = timezone.now()
    account.verify_code = random.choice(_site(judge).verify_codes)
    account.save()
    messages.success(request, _('Verification started. Follow the instructions below.'))


def _verify(request, profile, judge):
    account = RemoteAccount.objects.filter(user=profile, judge=judge).first()
    if account is None or account.is_verified or account.verify_started_at is None:
        messages.error(request, _('Start verification first.'))
        return

    if not cache.add('remote_judge:verify:%d' % profile.id, 1, timeout=VERIFY_THROTTLE_SECONDS):
        messages.error(request, _('Please wait %d seconds between checks.') % VERIFY_THROTTLE_SECONDS)
        return

    site = _site(judge)
    now = timezone.now()
    started = account.verify_started_at
    if now > started + VERIFY_WINDOW + timedelta(seconds=site.lag):
        messages.error(request, _('Verification expired, start again.'))
        return

    try:
        results = site.fetch_checked(account.handle, [account.verify_code], since=started, wait=5)
    except FetchError:
        messages.error(request, _('%s is not reachable right now, try again later.') % site.name)
        return

    success = next((
        result for result in results
        if result.state == REMOTE_RESULT_DONE and result.result == REMOTE_RESULT_CE and
        result.remote_code == account.verify_code and started <= result.submitted_at <= started + VERIFY_WINDOW
    ), None)
    if success is None:
        messages.error(request, _('No compile error from %s on that problem yet.') % account.handle)
        return

    taken = RemoteAccount.objects.filter(judge=judge, handle__iexact=success.handle, verified_at__isnull=False)
    if taken.exclude(user=profile).exists():
        messages.error(request, _('This handle is already linked to another account.'))
        return

    account.handle = success.handle
    account.verified_at = now
    account.rating = None
    account.rating_class = ''
    account.rating_checked_at = None
    account.save(update_fields=['handle', 'verified_at', 'rating', 'rating_class', 'rating_checked_at'])
    # Show the rating on the profile without waiting for the hourly refresh.
    transaction.on_commit(remote_judge_refresh_ratings.delay, robust=True)
    messages.success(request, _('%s account verified.') % site.name)


def _unlink(request, profile, judge):
    if RemoteAccount.objects.filter(user=profile, judge=judge).delete()[0]:
        messages.success(request, _('Account unlinked.'))


@login_required
def remote_accounts(request):
    profile = request.profile
    if request.method == 'POST':
        judge = request.POST.get('judge', '')
        action = request.POST.get('action', '')
        if judge not in dict(REMOTE_JUDGE_CHOICES):
            messages.error(request, _('Unknown remote judge.'))
        elif is_paused(judge) and action != 'unlink':
            messages.error(request, _('%s is paused for now. Please try again later.') % _site(judge).name)
        elif action == 'start':
            _start(request, profile, judge)
        elif action == 'verify':
            _verify(request, profile, judge)
        elif action == 'unlink':
            _unlink(request, profile, judge)
        else:
            messages.error(request, _('Unknown action.'))
        return HttpResponseRedirect(reverse('user_remote_accounts'))

    return render(request, 'user/remote-accounts.html', {
        'title': _('Linked judge accounts'),
        'tab': 'edit',
        'blocks': _sites_context(profile),
        'verify_window_minutes': int(VERIFY_WINDOW.total_seconds() // 60),
        'max_handle_length': HANDLE_MAX_LENGTH,
    })
