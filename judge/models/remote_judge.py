from django.db import models
from django.utils.translation import gettext_lazy as _

from judge.models.profile import Profile
from judge.models.submission import Submission
from judge.remote_judge.constants import SEARCHING, STALE_REASON_CHOICES, STATE_CHOICES
from judge.remote_judge.registry import REMOTE_JUDGE_CHOICES, get_remote_judge


class RemoteAccount(models.Model):
    user = models.ForeignKey(Profile, verbose_name=_('user'), on_delete=models.CASCADE,
                             related_name='remote_accounts')
    judge = models.CharField(max_length=20, verbose_name=_('remote judge'), choices=REMOTE_JUDGE_CHOICES)
    handle = models.CharField(max_length=100, verbose_name=_('handle'))
    verified_at = models.DateTimeField(verbose_name=_('verified at'), null=True, blank=True)
    verify_started_at = models.DateTimeField(verbose_name=_('verification started at'), null=True, blank=True)
    verify_code = models.CharField(max_length=64, verbose_name=_('verification problem'), blank=True)
    rating = models.IntegerField(verbose_name=_('rating'), null=True, blank=True)
    rating_class = models.CharField(max_length=40, verbose_name=_('rating colour class'), blank=True)
    rating_checked_at = models.DateTimeField(verbose_name=_('rating checked at'), null=True, blank=True)

    class Meta:
        unique_together = ('user', 'judge')
        verbose_name = _('remote account')
        verbose_name_plural = _('remote accounts')

    @property
    def is_verified(self):
        return self.verified_at is not None

    def __str__(self):
        return '%s: %s@%s' % (self.user, self.handle, self.judge)

    @property
    def site(self):
        return get_remote_judge(self.judge)


class RemoteSubmission(models.Model):
    submission = models.OneToOneField(Submission, verbose_name=_('submission'), on_delete=models.CASCADE,
                                      primary_key=True, related_name='remote')
    judge = models.CharField(max_length=20, verbose_name=_('remote judge'), choices=REMOTE_JUDGE_CHOICES)
    handle = models.CharField(max_length=100, verbose_name=_('handle'))
    remote_code = models.CharField(max_length=64, verbose_name=_('remote problem code'))
    state = models.CharField(max_length=10, verbose_name=_('state'), choices=STATE_CHOICES, default=SEARCHING,
                             db_index=True)
    window_start = models.DateTimeField(verbose_name=_('window start'))
    window_end = models.DateTimeField(verbose_name=_('window end'))
    remote_id = models.CharField(max_length=32, verbose_name=_('remote submission id'), null=True, blank=True)
    remote_url = models.CharField(max_length=255, verbose_name=_('remote submission URL'), blank=True)
    remote_language = models.CharField(max_length=100, verbose_name=_('remote language'), blank=True)
    stale_reason = models.CharField(max_length=20, verbose_name=_('stale reason'), choices=STALE_REASON_CHOICES,
                                    blank=True)
    attempt = models.PositiveIntegerField(verbose_name=_('attempt'), default=0)
    next_check_at = models.DateTimeField(verbose_name=_('next check at'), null=True, blank=True, db_index=True)
    deadline = models.DateTimeField(verbose_name=_('deadline'), null=True, blank=True)

    class Meta:
        unique_together = ('judge', 'remote_id')
        verbose_name = _('remote submission')
        verbose_name_plural = _('remote submissions')

    def __str__(self):
        return '%s (%s %s)' % (self.submission_id, self.judge, self.state)

    @property
    def site(self):
        return get_remote_judge(self.judge)
