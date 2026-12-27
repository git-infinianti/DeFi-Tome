from django.contrib import admin

from .models import DiscordLink


@admin.register(DiscordLink)
class DiscordLinkAdmin(admin.ModelAdmin):
    list_display = ('user', 'discord_username', 'discord_user_id', 'linked_at')
    search_fields = ('user__username', 'discord_username', 'discord_user_id')
    readonly_fields = ('linked_at',)
