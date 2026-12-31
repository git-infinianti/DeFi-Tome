"""What a player builds for themselves: a cabin for more quibs, a cart for larger hauls, and shutters against storms.

It costs timber and crystal, which grow back in the wild, and coins, which go to the chest of the town. Nothing is destroyed.
"""
from decimal import Decimal

from .models import COIN, CRYSTAL, TIMBER, Lease, Resident
from .options import COIN as AMOUNT, Option
from .turn import SATS, TownError, plain

BUILD = 'Buildings'
OPTIONS = (
    Option('build_timber', BUILD, 'Timber for the first level of a building', AMOUNT, Decimal(200), Decimal('0.00000001'),
           help='Each further level costs 2.2 times as much as the one before. There are 5.'),
    Option('build_crystal', BUILD, 'Crystal for the first level', AMOUNT, Decimal(50), Decimal('0.00000001')),
    Option('build_coin', BUILD, 'Coins for the first level', AMOUNT, Decimal(20), Decimal('0.00000001'), help='They go to the chest of the town.'),
)

CABIN, CART, SHUTTERS, TOOLS = 'cabin', 'cart', 'shutters', 'tools'
NAMES = {CABIN: 'Cabin', CART: 'Cart', SHUTTERS: 'Shutters', TOOLS: 'Tools'}
MOST_LEVELS = 5
ROOM, HAUL, STORM = 3, 8, 15


def level(settler, what):
    return settler.buildings.get(what, 0)


def room(settler):
    """How many quibs can live here. The free helper needs none of it."""
    return ROOM + level(settler, CABIN)


def used(settler):
    """How many live here, with those that are on their way in or out, and those that are rented out and come back."""
    here = settler.residents.exclude(status=Resident.GONE).filter(quib__isnull=False).count()
    return here + settler.lent.filter(status=Lease.RUNNING).count()


def has_room(settler):
    return used(settler) < room(settler)


def haul_percent(settler, good=None):
    """What the cart adds to every haul, in percent, 0 to 40, and the tools to one of timber or crystal. Less when they are worn."""
    from . import upkeep
    adds = HAUL * level(settler, CART) * upkeep.kept(settler, CART)
    if good in (TIMBER, CRYSTAL):
        adds += settler.land.rules['tool_percent'] * level(settler, TOOLS) * upkeep.kept(settler, TOOLS)
    return adds


def storm_percent(settler):
    """The part of the damage of a storm that the shutters prevent, in percent: 0 to 75. Less when they are worn."""
    from . import upkeep
    return STORM * level(settler, SHUTTERS) * upkeep.kept(settler, SHUTTERS)


def price(land, now_at):
    """What the level after `now_at` costs: unit -> sats, rounded up."""
    return {
        unit: -(-int(land.rules[f'build_{unit}'] * SATS) * 22 ** now_at // 10 ** now_at) for unit in (TIMBER, CRYSTAL, COIN)
    }


def build(turn, data):
    """data: what, and the `level` that the player wants to reach, so that a second tap never builds one more."""
    what = data.get('what')
    if not isinstance(what, str) or what not in NAMES:
        raise TownError('Choose what to build.')
    at = level(turn.settler, what)
    if at >= MOST_LEVELS:
        raise TownError(f'{NAMES[what]}: this is as good as it gets.')
    if 'level' in data and data['level'] != at + 1:
        raise TownError('This has changed since you looked. Please look again.')
    for unit, sats in price(turn.land, at).items():
        turn.move(turn.me, 'chest' if unit == COIN else 'wild', unit, sats)
    turn.settler.buildings = {**turn.settler.buildings, what: at + 1}
    turn.settler.save(update_fields=['buildings'])
    turn.note('build', what=what, level=at + 1)
    return {'what': what, 'level': at + 1}


ACTIONS = {'build': build}


def state(turn):
    """buildings: with what each gives now and after the next level, and `missing`: what the player still needs for that."""
    settler = turn.settler
    purse = {unit: 0 if settler is None else turn.balance(settler.owner, unit) for unit in (TIMBER, CRYSTAL, COIN)}
    shown = []
    for what, first, step in ((CABIN, ROOM, 1), (CART, 0, HAUL), (SHUTTERS, 0, STORM)):
        at = 0 if settler is None else level(settler, what)
        costs = None if at >= MOST_LEVELS else price(turn.land, at)
        shown.append({
            'what': what, 'name': NAMES[what], 'level': at, 'most': MOST_LEVELS, 'gives': first + step * at,
            'next': None if costs is None else first + step * (at + 1),
            'price': None if costs is None else {unit: plain(sats) for unit, sats in costs.items()},
            'missing': {} if costs is None else {unit: plain(sats - purse[unit]) for unit, sats in costs.items() if sats > purse[unit]},
        })
    return {
        'buildings': shown, 'room': ROOM if settler is None else room(settler), 'used': 0 if settler is None else used(settler),
    }
