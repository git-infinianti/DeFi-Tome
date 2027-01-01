"""What an admin chooses when opening a casino. Fixed from then on, so that nobody's odds or limits change halfway."""
from decimal import Decimal

from Quibloom.options import COIN, EVR, LEAST_EVR, PERCENT, WHOLE, YES_NO, Option, OptionError, _read_one, to_json

from .games import GAMES
from .games.base import CARDS, MINI, SLOTS

BETS, MACHINES, CHIPS, QUIBS, GAMES_GROUP = 'Bets', 'Slot machines', 'Chips', 'Quibs', 'Games'
KIND_NAMES = {MINI: 'Mini game', CARDS: 'Card game'}

OPTIONS = (
    Option('min_bet', BETS, 'Smallest bet', COIN, Decimal(1), Decimal('0.00000001')),
    Option('max_bet', BETS, 'Highest bet', COIN, Decimal(1000), Decimal('0.00000001'), 1_000_000_000,
           help='It is lower by itself where the bank could not pay the biggest win of a game.'),
    Option('risk_percent', BETS, 'Part of the bank that one round can win', PERCENT, Decimal(1), Decimal('0.01'), Decimal(10), places=2,
           help='1% keeps the bank safe from bad luck. With more, higher bets are possible and the bank can run empty sooner.'),
    Option('machine_share', MACHINES, 'Part of the bank for each slot machine at the start', PERCENT, Decimal(5), 0, Decimal(20), places=2,
           help='The casino opens with one machine of each kind, filled from the bank. 0 means that it opens without any. You can open, fill '
                'and close machines at any time, also ones that pay another coin.'),
    Option('chip_price', CHIPS, 'What a chip costs', EVR, Decimal('0.01'), 0, 1_000_000,
           help='Players buy chips from the bank for this much EVR. The casino never buys them back: players sell them to each other on the '
                'market or in swaps. 0 means that chips are not sold here, and that there is no jackpot.'),
    Option('jackpot_odds', MACHINES, 'One chip in so many wins the jackpot', WHOLE, 1_000_000, 1000, 1_000_000_000,
           help='80% of what is paid for chips goes into the jackpot, in EVR. Every chip bought with EVR that is bet on a slot machine is '
                'one chance, so a bet of 10 such chips has 10 chances. Chips from anywhere else, such as coins farmed in Quibloom, play '
                'as usual but have no chance at it. With a higher number the jackpot is won less often and grows larger.'),
    Option('quib_chips', QUIBS, 'Chips a day for a well-kept quib', COIN, Decimal(3), 0,
           help='From the bank, to a player whose quib in the linked Quibloom game is well looked after. Once a day for each quib, and never '
                'worth more than half of what it costs to keep one. 0 turns it off.'),
    Option('quib_treats', QUIBS, 'Treats for the quib after big wins', YES_NO, True,
           help='At most one item for its bag a day, when a round pays 20 times the bet or more.'),
    Option('holdem', GAMES_GROUP, "Texas Hold'em, between players", YES_NO, True,
           help='The bank takes no part and no cut.'),
    *(Option(f'game_{game.slug}', GAMES_GROUP, game.name, YES_NO, True, help=KIND_NAMES[game.kind]) for game in GAMES if game.kind != SLOTS),
)
BY_KEY = {option.key: option for option in OPTIONS}


def defaults():
    return {option.key: option.default for option in OPTIONS}


def read(values, units):
    """Options typed into the form (key -> text), checked. units: decimal places of the coin."""
    chosen = {option.key: _read_one(option, values.get(option.key), units) for option in OPTIONS}
    if chosen['max_bet'] < chosen['min_bet']:
        raise OptionError('Highest bet: it can\'t be lower than the smallest bet.')
    return chosen


def from_json(stored):
    """Stored options. An older casino can miss some, which are then off."""
    values = {}
    for option in OPTIONS:
        off = False if option.kind == YES_NO else option.default
        value = stored.get(option.key, off)
        values[option.key] = Decimal(value) if option.is_decimal else value
    return values


__all__ = ['BY_KEY', 'LEAST_EVR', 'OPTIONS', 'WHOLE', 'OptionError', 'defaults', 'from_json', 'read', 'to_json']
