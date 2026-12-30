"""What an admin chooses when opening a casino. Fixed from then on, so that nobody's odds or limits change halfway."""
from decimal import Decimal

from Quibloom.options import CHOICE, COIN, EVR, LEAST_EVR, PERCENT, WHOLE, YES_NO, Option, OptionError, _read_one, to_json

from .games import GAMES
from .games.base import CARDS, MINI, SLOTS

BETS, CHIPS, QUIBS, GAMES_GROUP = 'Bets', 'Chips', 'Quibs', 'Games'
KIND_NAMES = {SLOTS: 'Slot machine', MINI: 'Mini game', CARDS: 'Card game'}

OPTIONS = (
    Option('min_bet', BETS, 'Smallest bet', COIN, Decimal(1), Decimal('0.00000001')),
    Option('max_bet', BETS, 'Highest bet', COIN, Decimal(1000), Decimal('0.00000001'), 1_000_000_000,
           help='It is lower by itself where the bank could not pay the biggest win of a game.'),
    Option('risk_percent', BETS, 'Part of the bank that one round can win', PERCENT, Decimal(1), Decimal('0.01'), Decimal(10), places=2,
           help='1% keeps the bank safe from bad luck. With more, higher bets are possible and the bank can run empty sooner.'),
    Option('chip_price', CHIPS, 'What a chip costs', EVR, Decimal('0.01'), 0, 1_000_000,
           help='Players buy chips from the bank for this much EVR. They can sell back what they bought and did not lose, for the same '
                'price. 0 means that chips are not sold here. In a casino with EVR this is not used.'),
    Option('dividend_every', CHIPS, 'Pay dividends', CHOICE, 'month', choices=(
        ('day', 'Daily'), ('week', 'Weekly'), ('month', 'Monthly (every 30 days)'), ('year', 'Annually (every 365 days)'),
    ), help='The EVR of chips that were bought and lost goes to everyone who holds the coin, by how much they hold.'),
    Option('quib_chips', QUIBS, 'Chips a day for a well-kept quib', COIN, Decimal(5), 0,
           help='From the bank, to a player whose quib in Quibloom is well looked after. Once a day for each quib. 0 turns it off.'),
    Option('quib_treats', QUIBS, 'Treats for the quib after big wins', YES_NO, True,
           help='At most one item for its bag a day, when a round pays 20 times the bet or more.'),
    Option('holdem', GAMES_GROUP, "Texas Hold'em, between players", YES_NO, True,
           help='The bank takes no part and no cut.'),
    *(Option(f'game_{game.slug}', GAMES_GROUP, game.name, YES_NO, True, help=KIND_NAMES[game.kind]) for game in GAMES),
)
BY_KEY = {option.key: option for option in OPTIONS}


def defaults():
    return {option.key: option.default for option in OPTIONS}


def read(values, units):
    """Options typed into the form (key -> text), checked. units: decimal places of the coin."""
    chosen = {option.key: _read_one(option, values.get(option.key), units) for option in OPTIONS}
    if chosen['max_bet'] < chosen['min_bet']:
        raise OptionError('Highest bet: it can\'t be lower than the smallest bet.')
    if not any(value for key, value in chosen.items() if key.startswith('game_') or key == 'holdem'):
        raise OptionError('Games: choose at least one.')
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
