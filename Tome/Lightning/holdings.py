"""What a person can put up for sale, and what the asset page shows about it."""
from Practice.chain import NodeUnavailable, call, user_addresses
from Tome.rpc_client import get_current_network_mode
from Wallet.asset_names import normalize_asset_name
from Wallet.asset_tracking import classify_asset_type
from Wallet.models import TrackedAsset, TrackedAssetHolding

from .models import LightningListing

SELLABLE_TYPES = (TrackedAsset.ASSET_TYPE_MAIN, TrackedAsset.ASSET_TYPE_SUB, TrackedAsset.ASSET_TYPE_UNIQUE)


def can_be_sold(asset_name):
    """Ordinary assets only: no owner tokens, channels, qualifiers or restricted assets, and not EVR itself."""
    return asset_name != 'EVR' and classify_asset_type(asset_name) in SELLABLE_TYPES


def stored_assets(user):
    """What the site last saw this person holding. Works without the node."""
    holdings = TrackedAssetHolding.objects.select_related('asset').filter(
        user=user, asset__network_mode=get_current_network_mode(), quantity__gte=1,
    )
    return {
        holding.asset.symbol: int(holding.quantity) for holding in holdings if can_be_sold(holding.asset.symbol)
    }


def held_assets(user):
    """Assets this person holds at least one of, as {name: whole units}, and whether the node confirmed it."""
    totals = {}
    try:
        for address in user_addresses(user):
            for name, quantity in (call('listassetbalancesbyaddress', address) or {}).items():
                totals[name] = totals.get(name, 0) + quantity
    except NodeUnavailable:
        return stored_assets(user), False
    return {name: int(totals[name]) for name in sorted(totals) if totals[name] >= 1 and can_be_sold(name)}, True


def asset_page_context(user, asset_name):
    """The cheapest listing of an asset, and whether this visitor could sell it. Only reads the database."""
    name = normalize_asset_name(asset_name)
    if not can_be_sold(name):
        return {}
    listings = LightningListing.objects.here().filter(asset_name=name, status=LightningListing.STATUS_ACTIVE)
    return {
        'lightning_listing': listings.order_by('price_sats', 'id').first(),
        'lightning_can_sell': user.is_authenticated and name in stored_assets(user),
        'lightning_asset': name,
    }
