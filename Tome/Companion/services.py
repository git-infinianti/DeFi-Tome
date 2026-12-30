"""Read-only account and market summaries for the Discord companion.

Everything here comes from stored records. Nothing calls the node, derives
keys, or returns key material, so the bot can never spend from a DeFi Tome
wallet.
"""
from django.db.models import Q
from django.urls import reverse

from Announcements.services import (
    assets_of_interest,
    pending_deliveries,
    visible_announcements,
)
from Casino.leaderboard import casino_board, dealer_board, holdem_board, period_bounds
from DeFi.models import SwapOffer
from Lightning.models import LightningListing
from Listings.models import LimitOrder, TradingPair
from Wallet.addresses import stored_addresses
from Wallet.models import TrackedAssetHolding, WalletAddress, WalletProfile

NETWORKS = ('testnet', 'mainnet')
LIST_LIMIT = 10


def _number(value):
    text = format(value or 0, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _open_offers(network):
    return SwapOffer.objects.open().filter(network_mode=network)


def _offer_payload(offer):
    return {
        'id': offer.id,
        'offer_token': offer.offer_token,
        'offer_amount': _number(offer.offer_amount),
        'request_token': offer.request_token,
        'request_amount': _number(offer.request_amount),
        'expires_at': offer.expires_at.isoformat() if offer.expires_at else None,
        'path': reverse('accept_swap_offer', args=[offer.id]),
    }


def _receive_address(wallet, network):
    profile = WalletProfile.objects.select_related('address').filter(
        wallet=wallet, network_mode=network, is_main=True,
    ).first()
    if profile:
        return profile.address.address
    return WalletAddress.objects.filter(
        wallet=wallet, network_mode=network, is_change=False,
    ).order_by('account', 'index').values_list('address', flat=True).first()


def account_summary(user, network):
    wallet = getattr(user, 'user_wallet', None)
    wallet_payload = None
    if wallet is not None:
        updated_at = getattr(wallet, f'last_balance_update_{network}')
        wallet_payload = {
            'address': _receive_address(wallet, network),
            'evr_balance': _number(getattr(wallet, f'evr_liquidity_{network}')),
            'balance_updated_at': updated_at.isoformat() if updated_at else None,
        }

    holdings = TrackedAssetHolding.objects.select_related('asset').filter(
        user=user, asset__network_mode=network, quantity__gt=0,
    ).order_by('asset__symbol')
    offers = _open_offers(network).filter(initiator=user)
    orders = LimitOrder.objects.filter(
        user=user,
        trading_pair__network_mode=network,
        status__in=('pending', 'partial'),
    )
    return {
        'username': user.username,
        'network': network,
        'wallet': wallet_payload,
        'assets': [
            {'symbol': holding.asset.symbol, 'quantity': _number(holding.quantity)}
            for holding in holdings[:LIST_LIMIT]
        ],
        'asset_count': holdings.count(),
        'open_offers': offers.count(),
        'open_orders': orders.count(),
        'paths': {
            'portfolio': reverse('portfolio'),
            'offers': reverse('my_swap_offers'),
            'orders': reverse('my_orders'),
        },
    }


def available_offers(network, discord_user_id=''):
    """Open offers anyone may accept, plus those reserved for the linked user."""
    visible = Q(counterparty__isnull=True)
    offers = _open_offers(network)
    if discord_user_id:
        visible |= Q(counterparty__discord_link__discord_user_id=discord_user_id)
        offers = offers.exclude(initiator__discord_link__discord_user_id=discord_user_id)
    offers = offers.filter(visible).order_by('-created_at')
    return {
        'network': network,
        'total': offers.count(),
        'offers': [_offer_payload(offer) for offer in offers[:LIST_LIMIT]],
        'path': reverse('available_swap_offers'),
    }


def active_markets(network):
    markets = TradingPair.objects.filter(network_mode=network, is_active=True)
    return {
        'network': network,
        'total': markets.count(),
        'markets': [
            {
                'pair': f'{market.base_token}/{market.quote_token}',
                'quote_token': market.quote_token,
                'last_price': _number(market.last_price) if market.last_price else None,
                'path': reverse('dex_orderbook', args=[market.pair_slug]),
            }
            for market in markets.order_by('-volume_24h', 'base_token')[:LIST_LIMIT]
        ],
        'path': reverse('markets'),
    }


def bitcoin_offers(network):
    """Items for sale for bitcoin, newest first: test bitcoin on testnet, real bitcoin on mainnet."""
    listings = LightningListing.objects.select_related('seller').filter(
        network_mode=network, status=LightningListing.STATUS_ACTIVE,
    )
    return {
        'network': network,
        'total': listings.count(),
        'offers': [
            {
                'asset': listing.asset_name,
                'price_sats': listing.price_sats,
                'min_quantity': listing.min_quantity,
                'max_quantity': listing.max_quantity,
                'seller': listing.seller.username,
                'note': listing.note,
                'path': reverse('lightning_offer', args=[listing.token]),
            }
            for listing in listings.order_by('-created_at', '-id')[:LIST_LIMIT]
        ],
        'path': reverse('lightning_home'),
    }


def _announcement_payload(announcement):
    return {
        'id': announcement.id,
        'asset': announcement.asset_name,
        'title': announcement.title,
        'message': announcement.body,
        'link': announcement.link,
        'created_at': announcement.created_at.isoformat(),
        'path': reverse('explorer_asset_detail', args=[announcement.asset_name]),
    }


def latest_announcements(user, network):
    """News about what this person owns or follows."""
    announcements = visible_announcements(network, assets_of_interest(user, network))
    return {
        'network': network,
        'total': announcements.count(),
        'announcements': [_announcement_payload(item) for item in announcements[:LIST_LIMIT]],
        'path': reverse('announcements'),
    }


def announcement_deliveries(network):
    """Announcements the bot still has to send, each with the person to send it to."""
    return {
        'network': network,
        'deliveries': [
            {'discord_user_id': discord_user_id, 'announcement': _announcement_payload(item)}
            for discord_user_id, item in pending_deliveries(network)
        ],
    }


def leaderboard(network, period):
    """Public rankings of the arcade. Players who hid themselves are already left out.

    address: what a post that everyone can read calls the player, instead of the name. '' without a wallet.
    """
    starts_at, ends_at = period_bounds(period)
    boards = {
        'dealer': (dealer_board, ('place', 'name', 'won', 'played')),
        'holdem': (holdem_board, ('place', 'name', 'won', 'paid_won', 'played')),
        # best: the biggest win of one round, as a multiple of its bet.
        'casino': (casino_board, ('place', 'name', 'best', 'won', 'played')),
    }
    rows = {key: board(period, network, LIST_LIMIT) for key, (board, _fields) in boards.items()}
    addresses = stored_addresses([row['player_id'] for board in rows.values() for row in board], network)
    return {
        'network': network,
        'period': period,
        'starts_at': starts_at.isoformat() if starts_at else None,
        'ends_at': ends_at.isoformat() if ends_at else None,
        **{
            key: [{**{field: row[field] for field in fields}, 'address': addresses.get(row['player_id'], '')} for row in rows[key]]
            for key, (_board, fields) in boards.items()
        },
        'path': reverse('casino_leaderboard'),
    }
