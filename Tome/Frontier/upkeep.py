"""Everyday spending: quibs eat, and what players built wears out until they repair it.

Everything it costs goes back to the wild, and follows what an average quib gathers at the moment (work.a_day), so it stays the
same part of what people earn, however many play and however much is left.

A quib of a player eats once a day. A day's meal is food_percent of the berries that it would gather in 24 hours. Players feed ahead for up to
7 days. A hungry quib is never harmed: it brings less, and does not start to guard, scout or sail. The free helper never eats. On guard,
at sea and while scouting it is fed there, so nothing happens to it if its time runs out meanwhile.

The cart, the tools and the cabin wear with every second of a trip, and the shutters with every trip that a storm hits. The further the use
gets to wear_hours, the less a building helps. A worn cabin makes quibs eat more, up to half. Nothing breaks: a repair makes it as new.
"""
from fractions import Fraction

from .models import BERRY, CRYSTAL, TIMBER, Resident  # noqa: F401
from .options import PERCENT, WHOLE, Option

FOOD = 'Food and repairs'
OPTIONS = (
    Option('food_percent', FOOD, 'What a quib eats in a day, compared with the berries that it could gather in that day', PERCENT, 12, 0, 100, missing=0,
           help='The berries go back to the wild. With 0 nobody has to eat. The free helper never eats.'),
    Option('hungry_percent', FOOD, 'What a hungry quib brings from a trip', PERCENT, 50, 0, 100,
           help='Compared with one that ate. It also can not guard, scout or sail until it ate.'),
    Option('tool_percent', FOOD, 'More timber and crystal with each level of the tools', PERCENT, 6, 0, 50, missing=0,
           help='Tools are a building like the cart. With 0 there are none.'),
    Option('wear_hours', FOOD, 'Hours of trips until a building is worn out', WHOLE, 1000, 0, 1_000_000, missing=0,
           help='The more it is worn, the less it helps. With 0 nothing wears out.'),
    Option('repair_percent', FOOD, 'What a repair costs, compared with what the building brought', PERCENT, 25, 0, 100,
           help='Half in timber, half in crystal. They go back to the wild.'),
)

# What a building brings at each level, for the price of a repair: see _repair().
FEED_DAYS, FEED_AHEAD = (1, 3, 7), 7
WORN_CABIN_EATS = 50


# ---------- What the other parts ask ----------

def before_job(turn, resident, job):
    """residents.give_job() is about to give a quib this job. Raises TownError when it is too hungry for it."""


def strength(turn, resident):
    """The part of a usual haul that a quib brings, as a Fraction: 1, or less when it is hungry."""
    return Fraction(1)


def kept(settler, what):
    """How much of its help a building still gives, as a Fraction from 0 (worn out) to 1 (as new)."""
    return Fraction(1)


def wear_out(turn, settler, good, seconds):
    """A trip for a good begins: it wears the cart, the cabin and, for timber and crystal, the tools."""


def wear_shutters(settler, seconds):
    """A storm hit a trip that long."""


def renew(settler, what):
    """build.py built another level, which makes all of it new."""


ACTIONS = {}


def state(turn):
    """
    food   null when nobody has to eat, or {percent, hungry_percent, hungry, ahead: {days: cost}}
           hungry: how many quibs of the player are. ahead: berries to feed all of them until so many days from now, for 1, 3 and 7
    quibs  id -> {left, is_hungry, a_day, ahead: {days: cost}}. left: seconds until it is hungry. Not the helper
    wear   null when nothing wears out, or {
             buildings: what -> {condition, price: {timber, crystal}, missing: {good: sats}}, only those that were built,
             all: {price, missing}}: what it costs to repair everything
           condition: percent, 100 for as new, one decimal place. missing: what the player needs and doesn't have
    """
    return {'food': None, 'quibs': {}, 'wear': None}
