from django.contrib import admin

from .models import Announcement


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    """Published announcements cannot change; staff can only hide them here."""

    list_display = ('title', 'asset_name', 'network_mode', 'author', 'status', 'is_hidden', 'created_at')
    list_filter = ('network_mode', 'status', 'is_hidden')
    search_fields = ('title', 'body', 'asset_name', 'txid')

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in Announcement._meta.fields if field.name != 'is_hidden']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
