from django.contrib import admin
from .models import Alert, MembershipPlan, UserMembership, UserProfile

# Register your models here.
@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'theme', 'created_at', 'updated_at')
    list_filter = ('theme', 'created_at')
    search_fields = ('user__username', 'user__email')
    readonly_fields = ('created_at', 'updated_at')
    fieldsets = (
        ('User Information', {
            'fields': ('user', 'theme')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(MembershipPlan)
class MembershipPlanAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active', 'created_at', 'updated_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('code', 'name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(UserMembership)
class UserMembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'plan', 'status', 'starts_at', 'expires_at', 'updated_at')
    list_filter = ('status', 'plan', 'starts_at', 'expires_at')
    search_fields = ('user__username', 'user__email', 'plan__code', 'plan__name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    """What staff were emailed about. Settings/alerts.py keeps these; nobody edits them by hand."""
    list_display = ('key', 'active', 'first_seen_at', 'last_seen_at', 'last_emailed_at', 'emails_sent', 'cleared_at')
    list_filter = ('active',)
    search_fields = ('key', 'message')
    readonly_fields = [field.name for field in Alert._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
