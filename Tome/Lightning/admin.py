from django.contrib import admin

from Wallet.encryption import EncryptedTextField

from . import models


class ReadOnlyAdmin(admin.ModelAdmin):
    """Staff can look, but a trade only moves through seller.py and buyer.py. Keys are never shown."""

    hidden = ('certificate', 'spend_tx', 'funding_tx', 'raw_tx')

    def _is_hidden(self, field):
        return isinstance(field, EncryptedTextField) or field.name in self.hidden

    def get_exclude(self, request, obj=None):
        return [field.name for field in self.model._meta.fields if self._is_hidden(field)]

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields if not self._is_hidden(field)]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(models.LightningNode)
class LightningNodeAdmin(ReadOnlyAdmin):
    list_display = ('user', 'network_mode', 'name', 'url', 'updated_at')

    def has_delete_permission(self, request, obj=None):
        return admin.ModelAdmin.has_delete_permission(self, request, obj)


@admin.register(models.LightningListing)
class LightningListingAdmin(ReadOnlyAdmin):
    list_display = ('asset_name', 'network_mode', 'price_sats', 'seller', 'status', 'is_shared', 'created_at')
    list_filter = ('network_mode', 'status', 'is_shared')
    search_fields = ('asset_name', 'token', 'seller__username')


@admin.register(models.LightningSale)
class LightningSaleAdmin(ReadOnlyAdmin):
    list_display = ('id', 'network_mode', 'asset_name', 'quantity', 'sats', 'status', 'error', 'created_at')
    list_filter = ('network_mode', 'status',)
    search_fields = ('asset_name', 'payment_hash', 'funding_txid', 'spend_txid', 'lock_address')


@admin.register(models.Payout)
class PayoutAdmin(ReadOnlyAdmin):
    list_display = ('id', 'network_mode', 'user', 'sats', 'status', 'txid', 'error', 'created_at')
    list_filter = ('network_mode', 'status',)
    search_fields = ('user__username', 'address', 'txid')


@admin.register(models.LightningPurchase)
class LightningPurchaseAdmin(ReadOnlyAdmin):
    list_display = ('id', 'network_mode', 'asset_name', 'quantity', 'sats', 'buyer', 'status', 'error', 'created_at')
    list_filter = ('network_mode', 'status',)
    search_fields = ('asset_name', 'token', 'payment_hash', 'funding_txid', 'spend_txid', 'lock_address')


@admin.register(models.SharedOffer)
class SharedOfferAdmin(ReadOnlyAdmin):
    list_display = ('asset_name', 'network_mode', 'author', 'is_open', 'event_at')
    list_filter = ('network_mode', 'is_open',)
    search_fields = ('asset_name', 'author', 'offer_id')
