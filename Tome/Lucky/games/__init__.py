"""All games of the casino, in the order of the lobby."""
import hashlib
import json
from fractions import Fraction

from .cards import DECK, Baccarat, Blackjack, HighLow, ThreeCard, VideoPoker
from .machines import LuckyLanterns, NightGarden, Starfall, TidePool
from .minis import LightDrop, Scratch, Thorns, Wheel

GAMES = (
    LuckyLanterns(), NightGarden(), TidePool(), Starfall(),
    Wheel(), LightDrop(), Scratch(), Thorns(),
    Blackjack(), VideoPoker(), ThreeCard(), Baccarat(), HighLow(),
)
BY_SLUG = {game.slug: game for game in GAMES}

# Goes up with every change to how a game is played, also one that is only in its code.
VERSION = 1

# What decides results. Names, texts and the numbers told about a game are left out.
_RULES = (
    'reels', 'lines', 'scatter_pays', 'free_spins', 'free_times', 'boosts', 'most_paid', 'wheels', 'rows', 'edge', 'fields', 'cards',
    'bonus', 'exposure', 'most_staked',
)


def _plain(value):
    """The same as lists, numbers and texts. The order of a dict is kept, because it can matter."""
    if isinstance(value, dict):
        return [[key, _plain(one)] for key, one in value.items()]
    if isinstance(value, (list, tuple)):
        return [_plain(one) for one in value]
    return str(value) if isinstance(value, Fraction) else value


def _rules(game):
    rules = {name: _plain(getattr(game, name)) for name in _RULES if hasattr(game, name)}
    rules['choices'] = [value for value, *_label in game.choices]
    if hasattr(game, 'symbols'):
        rules['symbols'] = [[letter, _plain(pays)] for letter, (_name, pays) in game.symbols.items()]
    if hasattr(game, 'prizes'):
        rules['prizes'] = [[symbol, multiple, count] for symbol, _name, multiple, count in game.prizes]
    if isinstance(getattr(game, 'pays', None), dict):
        # Video poker keeps the name of each hand next to what it pays.
        rules['pays'] = [[key, pays[1] if isinstance(pays[0], str) else _plain(pays)] for key, pays in game.pays.items()]
    return rules


def fingerprint():
    """One text for the rules of all games. It changes when anything that decides a result does."""
    whole = {'version': VERSION, 'deck': DECK, 'games': {game.slug: _rules(game) for game in GAMES}}
    return hashlib.sha256(json.dumps(whole, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
