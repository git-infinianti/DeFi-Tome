from django.contrib import admin

from .models import PlayerSettings


@admin.register(PlayerSettings)
class PlayerSettingsAdmin(admin.ModelAdmin):
    """Read-only, so that nobody can loosen a player's limit or end their break for them."""

    list_display = ('user', 'daily_cap_evr', 'break_until', 'hide_from_leaderboard')
    readonly_fields = tuple(field.name for field in PlayerSettings._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
