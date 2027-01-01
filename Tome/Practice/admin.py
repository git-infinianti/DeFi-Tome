from django.contrib import admin

from . import models


@admin.register(models.ChainAction)
class ChainActionAdmin(admin.ModelAdmin):
    list_display = ('id', 'kind', 'user', 'status', 'txid', 'created_at')
    list_filter = ('status', 'kind')
    search_fields = ('txid', 'summary')


@admin.register(models.Loan)
class LoanAdmin(admin.ModelAdmin):
    list_display = ('ticket_asset', 'market', 'borrower', 'status', 'principal', 'shortfall', 'created_at')
    list_filter = ('status',)
    search_fields = ('ticket_asset',)


for model in (
    models.PracticeIssuer, models.TokenPool, models.LendingMarket,
    models.SavingsDesk, models.SavingsBond, models.PriceSource, models.PriceReport,
):
    admin.site.register(model)
