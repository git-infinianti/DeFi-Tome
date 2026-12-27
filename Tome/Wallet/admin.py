from django.contrib import admin
from .models import AssetCreationRequest, RetiredWallet, UserWallet, WalletProfile, WalletPreferences, TrackedAsset, TrackedAssetHolding, SafeTradeCredentials

# Register your models here.
class SecretBearingAdmin(admin.ModelAdmin):
	"""Show records without their secrets, and never let the admin reassign them.

	Handing a wallet to another account would let that account's password open it.
	"""

	def has_add_permission(self, request):
		return False

	def has_change_permission(self, request, obj=None):
		return False

	def has_delete_permission(self, request, obj=None):
		return False


@admin.register(UserWallet)
class UserWalletAdmin(SecretBearingAdmin):
	exclude = ('entropy', 'passphrase')


@admin.register(RetiredWallet)
class RetiredWalletAdmin(SecretBearingAdmin):
	exclude = ('entropy', 'passphrase')


@admin.register(SafeTradeCredentials)
class SafeTradeCredentialsAdmin(SecretBearingAdmin):
	exclude = ('api_key', 'api_secret')


admin.site.register(WalletProfile)
admin.site.register(WalletPreferences)


@admin.register(TrackedAsset)
class TrackedAssetAdmin(admin.ModelAdmin):
	list_display = ('symbol', 'network_mode', 'asset_type', 'units', 'total_quantity', 'updated_at')
	list_filter = ('network_mode', 'asset_type')
	search_fields = ('symbol',)


admin.site.register(TrackedAssetHolding)
admin.site.register(AssetCreationRequest)
