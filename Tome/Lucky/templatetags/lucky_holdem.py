from django import template

from Lucky import holdem, quib_link
from Lucky.models import Seat
from Lucky.proof import coins, plain
from Poker.services import TURN_CHOICES

register = template.Library()

# What the form suggests, in smallest bets.
USUAL_BUY_IN = 10


@register.simple_tag
def holdem_tables(house, user):
    """What the floor of a casino shows about Hold'em. Nothing where there are no tables."""
    mine, free = holdem.tables_of(house, user)
    if not (house.rules['holdem'] or mine):
        return None
    seat = Seat.objects.filter(house=house, user=user).first() if user.is_authenticated else None
    balance, least = coins(seat.balance_sats) if seat else 0, house.rules['min_bet']
    usual = least * USUAL_BUY_IN
    return {
        'mine': mine, 'free': free, 'balance': balance, 'least': least, 'seats': holdem.SEATS, 'turns': TURN_CHOICES,
        # Somebody who takes a break from betting isn't invited to it.
        'can_open': (
            house.status == house.STATUS_OPEN and house.rules['holdem'] and balance >= least and not quib_link.is_on_break(user)
        ),
        'usual': plain(usual if balance >= usual else least),
    }
