"""Whether a wallet ever received enough EVR for the daily wheel. It doesn't have to be there any more.

What counts is EVR from an address that this site has no key for. So free EVR for new accounts, change, and what other
players or games here paid don't count. Moving the same EVR through many accounts from outside does, so each account
also has to make a quib, which costs EVR.
"""
from decimal import Decimal

from django.core.cache import cache

from Practice.chain import PracticeError
from Quibloom.network import evr_name
from Welcome.recovery_words import from_outside

from .models import WheelDeposit
from .network import on_its_network
from .proof import plain

NEEDED = Decimal(100)
# How long an amount that is too low is remembered, so that opening pages doesn't keep the node busy.
KEPT_SECONDS = 60


@on_its_network
def why_not(house, user):
    """What is missing, as a sentence, or '' once enough came in."""
    if WheelDeposit.objects.filter(user=user, network_mode=house.network_mode).exists():
        return ''
    coin, key = evr_name(house.network_mode), f'wheel-deposit-{house.network_mode}-{user.pk}'
    amount = cache.get(key)
    if amount is None:
        try:
            amount = from_outside(user, NEEDED)
        except PracticeError:
            return f'The site can\'t check right now whether your wallet received {NEEDED} {coin}. Try again in a moment.'
        if amount >= NEEDED:
            WheelDeposit.objects.get_or_create(user=user, network_mode=house.network_mode)
            return ''
        cache.set(key, amount, KEPT_SECONDS)
    return (f'Put {NEEDED} {coin} into your wallet first, from outside this site. So far it received {plain(amount)} {coin} that way. '
            'You can do it in parts, and you don\'t have to keep it there. New deposits show up here within a few minutes.')
