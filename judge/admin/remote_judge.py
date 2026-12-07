from django.contrib import admin, messages
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from judge.remote_judge.constants import STALE


class VerifiedListFilter(admin.SimpleListFilter):
    title = parameter_name = 'verified'

    def lookups(self, request, model_admin):
        return (('yes', _('Yes')), ('no', _('No')))

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(verified_at__isnull=False)
        if self.value() == 'no':
            return queryset.filter(verified_at__isnull=True)


class RemoteAccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'judge', 'handle', 'verified_at', 'rating', 'rating_checked_at')
    list_filter = ('judge', VerifiedListFilter)
    list_select_related = ('user__user',)
    search_fields = ('handle', 'user__user__username')


class RemoteSubmissionAdmin(admin.ModelAdmin):
    list_display = ('submission', 'judge', 'handle', 'remote_code', 'state', 'stale_reason', 'next_check_at')
    list_filter = ('judge', 'state', 'stale_reason', 'submission__contest_object')
    list_select_related = ('submission',)
    search_fields = ('handle', 'remote_code', 'remote_id')
    date_hierarchy = 'submission__date'
    actions = ['recheck']
    actions_on_bottom = actions_on_top = True

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description=_('Recheck selected stale submissions'))
    def recheck(self, request, queryset):
        from judge.remote_judge.service import recheck

        if not request.user.has_perm('judge.rejudge_submission'):
            self.message_user(request, gettext('You do not have the permission to rejudge submissions.'),
                              level=messages.ERROR)
            return
        count = recheck(queryset.filter(state=STALE))
        self.message_user(request, ngettext('%d remote submission was scheduled for checking.',
                                            '%d remote submissions were scheduled for checking.',
                                            count) % count)
