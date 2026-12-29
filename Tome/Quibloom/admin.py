from django.contrib import admin

from . import models


class ReadOnlyAdmin(admin.ModelAdmin):
    """For records of money that moved: looking is fine, changing them would only make them wrong."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(models.Garden)
class GardenAdmin(ReadOnlyAdmin):
    list_display = ('title', 'coin', 'status', 'created_by', 'created_at')
    list_filter = ('status',)
    search_fields = ('title', 'coin')


@admin.register(models.Keeper)
class KeeperAdmin(ReadOnlyAdmin):
    list_display = ('user', 'garden', 'earned_sats', 'care_sats', 'updated_at')
    list_select_related = ('user', 'garden')
    list_filter = ('garden',)
    search_fields = ('user__username',)


@admin.register(models.Payout)
class PayoutAdmin(ReadOnlyAdmin):
    list_display = ('id', 'keeper', 'amount', 'fee_paid_by_game', 'action', 'created_at')
    list_select_related = ('keeper', 'action')
    list_filter = ('keeper__garden',)
    search_fields = ('keeper__user__username', 'action__txid', 'proof_cid')


@admin.register(models.ProofEntry)
class ProofEntryAdmin(ReadOnlyAdmin):
    list_display = ('id', 'keeper', 'kind', 'amount_sats', 'payout', 'created_at')
    list_select_related = ('keeper', 'payout')
    list_filter = ('kind', 'keeper__garden')


@admin.register(models.Order)
class OrderAdmin(ReadOnlyAdmin):
    list_display = ('id', 'keeper', 'total', 'burned', 'delivered_at', 'action', 'created_at')
    list_select_related = ('keeper', 'action')
    list_filter = ('keeper__garden',)
    search_fields = ('keeper__user__username', 'action__txid')
