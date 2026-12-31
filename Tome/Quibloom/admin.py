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
    list_display = ('title', 'network_mode', 'coin', 'status', 'created_by', 'created_at')
    list_filter = ('network_mode', 'status')
    search_fields = ('title', 'coin')


@admin.register(models.Keeper)
class KeeperAdmin(ReadOnlyAdmin):
    list_display = ('user', 'garden', 'earned_sats', 'care_sats', 'updated_at')
    list_select_related = ('user', 'garden')
    list_filter = ('garden',)
    search_fields = ('user__username',)


@admin.register(models.Payout)
class PayoutAdmin(ReadOnlyAdmin):
    list_display = ('id', 'keeper', 'amount', 'action', 'created_at')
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


@admin.register(models.Quib)
class QuibAdmin(ReadOnlyAdmin):
    # The draw is not here, because what is in an egg is a surprise for its player. Pages show it once it hatched.
    fields = ('garden', 'keeper', 'status', 'asset', 'commitment', 'paid_until', 'left_reason', 'left_at', 'burn_proof_cid', 'created_at')
    list_display = ('__str__', 'garden', 'keeper', 'status', 'left_at', 'created_at')
    list_select_related = ('garden', 'keeper')
    list_filter = ('status', 'garden')
    search_fields = ('asset', 'keeper__user__username')


@admin.register(models.Upkeep)
class UpkeepAdmin(ReadOnlyAdmin):
    list_display = ('id', 'quib', 'keeper', 'period', 'count', 'amount', 'coin_amount', 'settled_at', 'action', 'created_at')
    list_select_related = ('quib', 'keeper', 'action')
    list_filter = ('period', 'quib__garden')
    search_fields = ('quib__asset', 'action__txid')


@admin.register(models.InterestPayout)
class InterestPayoutAdmin(ReadOnlyAdmin):
    list_display = ('id', 'keeper', 'evr', 'coin', 'action', 'created_at')
    list_select_related = ('keeper', 'action')
    list_filter = ('keeper__garden',)
    search_fields = ('keeper__user__username', 'action__txid')


@admin.register(models.QuibMove)
class QuibMoveAdmin(ReadOnlyAdmin):
    list_display = ('id', 'quib', 'kind', 'keeper', 'settled_at', 'action', 'created_at')
    list_select_related = ('quib', 'keeper', 'action')
    list_filter = ('kind', 'quib__garden')
    search_fields = ('quib__asset', 'action__txid')


@admin.register(models.Outage)
class OutageAdmin(ReadOnlyAdmin):
    list_display = ('start', 'end')
