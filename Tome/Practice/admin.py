from django.contrib import admin

from . import models


@admin.register(models.ChainAction)
class ChainActionAdmin(admin.ModelAdmin):
    list_display = ('id', 'kind', 'user', 'status', 'txid', 'created_at')
    list_filter = ('status', 'kind')
    search_fields = ('txid', 'summary')


for model in (
    models.PracticeIssuer, models.TokenPool, models.LendingMarket, models.Loan,
    models.SavingsDesk, models.SavingsBond, models.PriceSource, models.PriceReport,
):
    admin.site.register(model)
