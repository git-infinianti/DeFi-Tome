"""What only uses test coins, and is closed while the site is on the main network.

Every such check asks feature_available(). Someone can still finish what was going on before.
"""
from datetime import timedelta

from django.utils import timezone

from Tome.rpc_client import NETWORK_TESTNET

FEATURES = {
    'pools': 'Token pools',
    'lending': 'Lending',
    'savings': 'Savings',
    'dealer': 'The dealer game',
    'holdem': "Hold'em",
    'quibloom': 'Quibloom',
    'bitcoin': 'Buying and selling with bitcoin',
}


def feature_available(key, network):
    """Whether people can start using this part on this network."""
    if key not in FEATURES:
        raise ValueError(f'No such feature: {key}')
    return network == NETWORK_TESTNET


# The views of each part: open while any of these features is.
VIEWS = {
    'Practice.views': ('pools', 'lending', 'savings'),
    'Practice.pool_views': ('pools',),
    'Practice.lending_views': ('lending',),
    'Practice.price_views': ('lending',),
    'Practice.savings_views': ('savings',),
    'Listings.dec_views': ('dealer',),
    'Casino.views': ('dealer', 'holdem'),
    'Poker.views': ('holdem',),
    'Quibloom.views': ('quibloom',),
    'Quibloom.api': ('quibloom',),
    'Lightning.views': ('bitcoin',),
    'Lightning.bitcoin_views': ('bitcoin',),
}
# The games together have one page, which shows those that are open.
VIEWS_BY_NAME = {'dec_poker_lobby': ('dealer', 'holdem', 'quibloom')}


def _open_hands(user):
    """Dealer hands that wait for a choice or for their prize."""
    from Listings.models import DecPokerHand
    return DecPokerHand.objects.exclude(opening_wager_evr=0).filter(player=user, settlement_status__in=(
        DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
        DecPokerHand.SETTLEMENT_STATUS_ACCEPTED,
        DecPokerHand.SETTLEMENT_STATUS_SETTLING,
    ))


def _is_finishing_hand(request, instance_id):
    """A dealer hand that was dealt can still be played out, and its result seen for a day."""
    from Listings.models import DecPokerHand
    if request.method == 'POST':
        # Read the way the view reads it.
        return (
            str(request.POST.get('action') or '').strip().lower() == 'choose'
            and _open_hands(request.user).filter(game_instance=instance_id).exists()
        )
    return _open_hands(request.user).filter(game_instance=instance_id).exists() or DecPokerHand.objects.filter(
        player=request.user, game_instance=instance_id, created_at__gt=timezone.now() - timedelta(days=1),
    ).exists()


# Finishing, getting out, proof of what happened, and pictures that items link to.
STILL_OPEN = {
    **dict.fromkeys((
        'poker_table', 'poker_state', 'poker_act', 'poker_back', 'poker_leave', 'poker_close', 'poker_hand',
        'lightning_purchase', 'lightning_purchase_status', 'lightning_purchase_cancel', 'lightning_end',
        'lightning_payout', 'lightning_mine', 'dec_poker_hand_verify', 'quibloom_proof', 'quibloom_quib',
        'quibloom_picture', 'quibloom_example',
    )),
    'dec_poker_instance': _is_finishing_hand,
}


def closed_part(request, view, view_kwargs):
    """The name of the closed part this view belongs to. None if it is open, or needed to finish something."""
    name = request.resolver_match.url_name
    features = VIEWS_BY_NAME.get(name) or VIEWS.get(view.__module__)
    if not features or any(feature_available(key, request.site_network) for key in features):
        return None
    if name in STILL_OPEN:
        may_use = STILL_OPEN[name]
        if may_use is None or request.user.is_authenticated and may_use(request, *view_kwargs.values()):
            return None
    return FEATURES[features[0]] if len(features) == 1 else 'This part of the site'


def unfinished(user):
    """What someone still has open on the test network, as (name, url name, argument)."""
    from Lightning.models import LightningPurchase
    from Listings.models import DecPokerHand
    from Poker.models import PokerSeat, PokerTable
    if not user.is_authenticated:
        return []
    seats = PokerSeat.objects.filter(
        player=user, left_at=None,
        table__status__in=(PokerTable.STATUS_WAITING, PokerTable.STATUS_CONFIRMING, PokerTable.STATUS_PLAYING),
    ).select_related('table')
    purchases = LightningPurchase.objects.filter(buyer=user, status__in=LightningPurchase.OPEN_STATUSES)
    return [
        *((f'Your seat at {seat.table.name}', 'poker_table', seat.table_id) for seat in seats),
        *((
            'A hand waiting for your choice'
            if hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE else 'A hand being paid out',
            'dec_poker_instance', hand.game_instance_id,
        ) for hand in _open_hands(user)),
        *((f'Your purchase of {purchase.asset_name}', 'lightning_purchase', purchase.token) for purchase in purchases),
    ]
