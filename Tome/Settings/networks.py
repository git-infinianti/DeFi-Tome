"""Which network the site is on.

The whole site is on one network at a time, chosen by an admin in Settings. test_only.py says
what stays closed on the main network.
"""
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, RPC, using_network_mode

from .models import SiteNetwork

CHAIN_NAMES = {NETWORK_MAINNET: 'main', NETWORK_TESTNET: 'test'}

def site_network():
    return SiteNetwork.objects.filter(pk=1).values_list('network', flat=True).first() or NETWORK_TESTNET


def set_site_network(network, user=None):
    SiteNetwork.objects.update_or_create(pk=1, defaults={'network': network, 'changed_by': user})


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
