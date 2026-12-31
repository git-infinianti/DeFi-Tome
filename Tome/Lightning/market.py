"""What is for sale for bitcoin, for every page of the site that shows it.

These pages have other things to show too, so nothing here asks a node: a silent one would hold
them up. How many are really left is checked when someone opens an offer.
"""
import math
import re
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from Wallet.asset_names import normalize_asset_name

from . import offers, relays, seller
from .errors import LightningError
from .forms import MAX_SATS
from .holdings import can_be_sold
from .models import LightningListing, LightningPurchase, LightningSale, SharedOffer

PAGE_SIZE = 60
# Other apps repeat their offers. One that has gone quiet can't be bought any more.
SHARED_OFFER_LIFETIME = timedelta(minutes=15)
OFFER_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')


def is_available():
    """Whether pages offer to buy and sell with bitcoin: test bitcoin on testnet, real bitcoin on mainnet.

    Always, because people can buy from sellers elsewhere, or connect their own node, before this site has one.
    """
    return True


# ---------- For sale ----------

def quantity_range(listing, left):
    """The smallest and largest number someone can buy now, or None when it can't be bought."""
    largest = min(listing.max_quantity, MAX_SATS // max(listing.price_sats, 1))
    if left is not None:
        largest = min(largest, left)
    return (listing.min_quantity, largest) if listing.is_active and largest >= listing.min_quantity else None


def shared_card(shared):
    """What the pages need from an offer made in another app, or None when it makes no sense."""
    try:
        content = shared.content
        # Other apps may sell parts of a coin. This site only buys whole ones.
        smallest, largest = math.ceil(content['asset_min_amount']), math.floor(content['asset_max_amount'])
        if largest < smallest:
            return None
        return {
            'offer': shared,
            'smallest': smallest,
            'largest': largest,
            'evr': content['evr_bundle_amount'],
            'sats': offers.price_sats(content, smallest),
        }
    except (LightningError, ArithmeticError, KeyError, TypeError, ValueError):
        return None


def current_shared_offers():
    """Offers from other apps that can be bought now, without the ones this site put there itself."""
    now = timezone.now()
    return SharedOffer.objects.here().filter(is_open=True, event_at__gte=now - SHARED_OFFER_LIFETIME).exclude(
        expires_at__lte=now,
    ).exclude(offer_id__in=LightningListing.objects.values('offer_id')).exclude(
        offer_id__in=LightningSale.objects.values('offer_id'),
    )


def shared_cards(asset=None):
    if not relays.is_configured():
        return []
    found = current_shared_offers()
    if asset:
        found = found.filter(asset_name=asset)
    return [card for card in map(shared_card, found[:PAGE_SIZE]) if card and OFFER_ID.fullmatch(card['offer'].offer_id)]


def for_sale(user, asset=None, own=False):
    """Offers to buy with bitcoin, newest first. A person's own are left out unless asked for."""
    if not is_available():
        return []
    listings = LightningListing.objects.here().filter(status=LightningListing.STATUS_ACTIVE).select_related('seller').defer(
        'refund_key', 'nostr_key',
    )
    if asset:
        listings = listings.filter(asset_name=asset)
    if not own and user.is_authenticated:
        listings = listings.exclude(seller=user)
    cards = []
    for listing in listings[:PAGE_SIZE]:
        limits = quantity_range(listing, seller.known_left(listing))
        if limits:
            cards.append({
                'asset': listing.asset_name, 'smallest': limits[0], 'largest': limits[1],
                'sats': listing.price_sats * limits[0], 'each': listing.price_sats, 'seller': listing.seller.username, 'note': listing.note,
                'is_own': listing.seller_id == user.pk, 'at': listing.created_at,
                'url': reverse('lightning_offer', args=[listing.token]),
            })
    for card in shared_cards(asset):
        shared = card['offer']
        cards.append({
            'asset': shared.asset_name, 'smallest': card['smallest'], 'largest': card['largest'],
            'sats': card['sats'], 'each': card['sats'] / card['smallest'], 'seller': '', 'note': '', 'is_own': False,
            'at': shared.event_at, 'url': reverse('lightning_shared_offer', args=[shared.offer_id]),
        })
    return sorted(cards, key=lambda card: card['at'], reverse=True)


def cheapest_first(cards):
    return sorted(cards, key=lambda card: card['each'])


def coins(user):
    """Coins, not one-of-a-kind items, that can be bought with bitcoin: each with its best offer."""
    found = {}
    for card in cheapest_first(for_sale(user)):
        if '#' not in card['asset']:
            found.setdefault(card['asset'], {'best': card, 'count': 0})['count'] += 1
    return [{'asset': name, **found[name]} for name in sorted(found)]


def trade_context(user, asset):
    """How to buy and sell one coin or item for bitcoin, or None when it can't be traded that way."""
    name = normalize_asset_name(asset)
    if not is_available() or not can_be_sold(name):
        return None
    cards = cheapest_first(for_sale(user, name))
    return {'asset': name, 'best': cards[0] if cards else None, 'count': len(cards)}


# ---------- Together with swaps for coins ----------

def with_swaps(swap_offers, cards, shared=()):
    """Swaps for coins, those on other copies of DeFi Tome, and offers for bitcoin in one list, newest first."""
    items = [{'swap': offer, 'at': offer.created_at} for offer in swap_offers]
    items += [{'shared': offer, 'at': offer.created_at} for offer in shared]
    items += [{'bitcoin': card, 'at': card['at']} for card in cards]
    return sorted(items, key=lambda item: item['at'], reverse=True)


def own_listings(user):
    if not is_available():
        return []
    return LightningListing.objects.here().filter(seller=user).defer('refund_key', 'nostr_key')[:PAGE_SIZE]


def own_trades(user):
    """What someone bought and sold for bitcoin, also when it is still under way."""
    if not is_available():
        return []
    trades = [{'purchase': record, 'record': record, 'at': record.created_at} for record in (
        LightningPurchase.objects.here().filter(buyer=user)[:PAGE_SIZE]
    )]
    trades += [{'sale': record, 'record': record, 'at': record.created_at} for record in (
        LightningSale.objects.here().filter(listing__seller=user)[:PAGE_SIZE]
    )]
    return trades
