"""What an admin chooses when opening a town. Fixed from then on, so that nobody's terms change halfway.

Each part of the game has its options in its own module, as OPTIONS. Amounts of the coin and goods are Decimal in
Python and text in the database.
"""
from importlib import import_module

from Quibloom.options import CHOICE, COIN, EVR, PERCENT, WHOLE, YES_NO, Option, OptionError, _read_one  # noqa: F401

PARTS = ('work', 'build', 'market', 'granary', 'certificates', 'lodge', 'watch', 'voyages', 'guilds', 'runes', 'board', 'upkeep', 'rentals', 'night', 'hire', 'daycare', 'taxes')


def all_options():
    return tuple(option for part in PARTS for option in import_module(f'Frontier.{part}').OPTIONS)


def defaults():
    return {option.key: option.default for option in all_options()}


def read(values):
    """Options typed into the form, checked. What is missing gets its default."""
    chosen = {option.key: _read_one(option, values.get(option.key, option.default), 8) for option in all_options()}
    for part in PARTS:
        check = getattr(import_module(f'Frontier.{part}'), 'check_options', None)
        if check:
            check(chosen)  # raises OptionError
    return chosen


def to_json(values):
    from decimal import Decimal
    return {key: f'{value:f}' if isinstance(value, Decimal) else value for key, value in values.items()}


def from_json(stored):
    from decimal import Decimal
    found = {}
    for option in all_options():
        value = stored.get(option.key, option.default if option.missing is None else option.missing)
        found[option.key] = Decimal(str(value)) if option.is_decimal else value
    return found
