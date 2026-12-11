from django.contrib import admin, messages

from .forms import AdminTwoStepAuthenticationForm
from .models import TwoStepDevice

# Django admin asks for the two-step code too.
admin.site.login_form = AdminTwoStepAuthenticationForm
admin.site.login_template = 'users/admin_login.html'


@admin.register(TwoStepDevice)
class TwoStepDeviceAdmin(admin.ModelAdmin):
    """
    Super admins only. For an admin who lost their phone and their recovery
    codes: reset their two-step, and they set it up again at their next
    sign-in. The secret itself is never shown.
    """
    list_display = ('user', 'status', 'confirmed_at', 'codes_left')
    search_fields = ('user__email',)
    fields = ('user', 'status', 'confirmed_at', 'codes_left', 'created_at')
    readonly_fields = fields
    actions = ('reset_two_step',)

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def get_actions(self, request):
        actions = super().get_actions(request)
        # "Reset two-step" below says what deleting does here.
        actions.pop('delete_selected', None)
        return actions

    @admin.display(description='Status')
    def status(self, obj):
        return 'On' if obj.is_on else 'Setup not finished'

    @admin.display(description='Recovery codes left')
    def codes_left(self, obj):
        return obj.recovery_codes.filter(used_at__isnull=True).count()

    @admin.action(
        description='Reset two-step sign-in (they set it up again at next sign-in)',
        permissions=['delete'],
    )
    def reset_two_step(self, request, queryset):
        emails = list(queryset.values_list('user__email', flat=True))
        self.log_deletions(request, queryset)
        queryset.delete()
        self.message_user(
            request,
            f"Two-step sign-in was reset for {', '.join(emails) or 'nobody'}.",
            messages.SUCCESS,
        )
