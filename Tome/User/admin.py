from django.contrib import admin
from .models import EmailVerification, EvrmoreAuthenticationAddress, SocialAccount
from .sign_in_limit import LimitedAdminAuthenticationForm

admin.site.login_form = LimitedAdminAuthenticationForm

# Register your models here.
admin.site.register(EmailVerification)
admin.site.register(EvrmoreAuthenticationAddress)


@admin.register(SocialAccount)
class SocialAccountAdmin(admin.ModelAdmin):
    """Can be viewed and removed, but not pointed at another person's account."""

    list_display = ('user', 'provider', 'label', 'last_authenticated_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
