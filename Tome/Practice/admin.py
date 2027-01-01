from django.contrib import admin

from . import models


@admin.register(models.ChainAction)
class ChainActionAdmin(admin.ModelAdmin):
    list_display = ('id', 'kind', 'user', 'status', 'txid', 'created_at')
    list_filter = ('status', 'kind')
    search_fields = ('txid', 'summary')


admin.site.register(models.PracticeIssuer)
