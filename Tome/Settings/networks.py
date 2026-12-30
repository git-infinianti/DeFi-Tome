"""Which network the site is on.

The whole site is on one network at a time, chosen by an admin in Settings. Every part works the same
on both. A record stays on the network it was made on, and is finished there.
"""
from django.db import transaction
from django.dispatch import Signal

from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, RPC, using_network_mode

from .models import SiteNetwork

# Sent inside the transaction that moves the site, with previous and network.
network_changed = Signal()

CHAIN_NAMES = {NETWORK_MAINNET: 'main', NETWORK_TESTNET: 'test'}


def site_network():
    return SiteNetwork.objects.filter(pk=1).values_list('network', flat=True).first() or NETWORK_TESTNET


def set_site_network(network, user=None):
    """Move the whole site, and tell the parts that have to know (network_changed)."""
    with transaction.atomic():
        # The row is locked, so that two switches at once can't both see the old network.
        record, _created = SiteNetwork.objects.get_or_create(pk=1)
        previous = SiteNetwork.objects.select_for_update().get(pk=1).network
        record.network, record.changed_by = network, user
        record.save()
        if previous != network:
            network_changed.send(SiteNetwork, previous=previous, network=network)


def node_problem(network):
    """Why the site can't go on this network right now, or an empty string."""
    with using_network_mode(network):
        try:
            chain = RPC.getblockchaininfo().get('chain')
        except Exception:
            return f'The {network.title()} node of this site does not answer. Start it, then try again.'
    if chain != CHAIN_NAMES[network]:
        return f'The node set up for {network.title()} is on another network ({chain}). Check the RPC settings in .env.'
    return ''


def waiting_on(network):
    """Offers and orders from an earlier time on this network. They count again after the switch."""
    from DeFi.models import SwapOffer
    from django.utils import timezone
    from Listings.models import LimitOrder, StopLossOrder
    return {
        'offers': SwapOffer.objects.filter(
            network_mode=network, status='pending', expires_at__gt=timezone.now(),
        ).count(),
        'orders': LimitOrder.objects.filter(
            trading_pair__network_mode=network, status__in=('pending', 'partial'),
        ).count() + StopLossOrder.objects.filter(trading_pair__network_mode=network, status='pending').count(),
    }


def left_open(network):
    """What people have open on this network, as (how many, name). It waits, or finishes by itself, after a switch."""
    from Lightning.models import LightningPurchase
    from Listings.models import DecPokerHand
    from Poker.models import PokerTable
    waiting = waiting_on(network)
    found = (
        (waiting['offers'], 'swap offer'),
        (waiting['orders'], 'market order'),
        (PokerTable.objects.filter(network_mode=network, status__in=_open_tables()).count(), "Hold'em table"),
        (DecPokerHand.objects.filter(
            game_instance__network_mode=network, settlement_status=DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
        ).count(), 'dealer hand'),
        (LightningPurchase.objects.filter(network_mode=network, status__in=LightningPurchase.OPEN_STATUSES).count(),
         'bitcoin purchase'),
    )
    return [(count, name) for count, name in found if count]


def unfinished(user, network):
    """What someone can still finish on the other network than this one, as (name, url name, argument).

    A dealer hand is not listed, because it is played out by itself after five minutes.
    """
    from Lightning.models import LightningPurchase
    from Poker.models import PokerSeat
    seats = PokerSeat.objects.filter(
        player=user, left_at=None, table__status__in=_open_tables(),
    ).exclude(table__network_mode=network).select_related('table')
    purchases = LightningPurchase.objects.filter(
        buyer=user, status__in=LightningPurchase.OPEN_STATUSES,
    ).exclude(network_mode=network)
    return [
        *((f'Your seat at {seat.table.name}', 'poker_table', seat.table_id) for seat in seats),
        *((f'Your purchase of {purchase.asset_name}', 'lightning_purchase', purchase.token)
          for purchase in purchases),
    ]


def _open_tables():
    from Poker.models import PokerTable
    return PokerTable.STATUS_WAITING, PokerTable.STATUS_CONFIRMING, PokerTable.STATUS_PLAYING
