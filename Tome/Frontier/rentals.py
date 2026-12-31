"""Renting out quibs: a quib works for another player for some days, and always goes back to its owner."""
from .models import Resident  # noqa: F401
from .options import PERCENT, Option

OPTIONS = (
    Option('rent_fee', 'Rentals', 'Of the coins that a rented quib costs, for the chest', PERCENT, 5, 0, 50),
)

MOST_DAYS, MOST_SHARE = 14, 90
# The owner of a quib that only costs a share can call it back when it did not work for so long.
IDLE_DAYS = 2
MOST_SHOWN = 60


# ---------- What the other parts ask ----------

def before_job(turn, resident, job, ends):
    """residents.give_job() is about to give a quib this job. Raises TownError when a rented quib can't do it."""


def split(turn, resident, good, sats):
    """A haul comes home, and lies with 'trip:ID'. Gives the owner of a rented quib their share, and returns how much that was."""
    return 0


ACTIONS = {}


def tick(turn):
    """Quibs whose time is up go back to their owners, with a haul that nobody collected yet split as agreed."""


def state(turn):
    """
    fee, most_days, most_share, idle_days
    offers     [{id, player, is_mine, price, share, days, is_ready, resident}], newest first. price: coins a day. days: the most.
               player: the number of the owner. resident: as residents.show(). is_ready: false for an own offer that nobody sees now,
               because the quib is busy or is security. Those of others are always ready
    rented     [{id, resident, player, price, share, days, left, lasts}]: quibs that work for this player. resident: its id in me.residents.
               player: the owner. left, lasts: seconds
    lent       [{id, resident, player, price, share, days, left, lasts, brought: {good: sats}, can_call_back}]: quibs of this player that work for
               others. resident: as residents.show(), because it is not in me.residents. player: the renter
    can_offer  ids of quibs that this player could offer now
    """
    return {'fee': turn.rules['rent_fee'], 'most_days': MOST_DAYS, 'most_share': MOST_SHARE, 'idle_days': IDLE_DAYS,
            'offers': [], 'rented': [], 'lent': [], 'can_offer': []}
