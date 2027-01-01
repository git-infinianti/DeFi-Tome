"""The tables of the Counting House in the admin site."""
from django.contrib import admin

from .models import LendingMarket, Loan, PriceReport, PriceSource, SavingsBond, SavingsDesk, TokenPool


@admin.register(Loan)
class LoanAdmin(admin.ModelAdmin):
    list_display = ('ticket_asset', 'market', 'borrower', 'status', 'principal', 'shortfall', 'created_at')
    list_filter = ('status',)
    search_fields = ('ticket_asset',)


for model in (TokenPool, LendingMarket, SavingsDesk, SavingsBond, PriceSource, PriceReport):
    admin.site.register(model)
