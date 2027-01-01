"""What an admin chooses when opening a town.

An admin can change an option later (open.change_rules), like a central bank changes its rates: the change is a deed of the
town's record, which every guard replays, and a line of the money record (Chain/ledger.py). Options marked fixed only decide
how a town starts.

Each part of the game has its options in its own module, as OPTIONS. Amounts of the coin and goods are Decimal in
Python and text in the database.
"""
from importlib import import_module

from Quibloom.options import CHOICE, COIN, EVR, PERCENT, WHOLE, YES_NO, Option, OptionError, _read_one  # noqa: F401

PARTS = ('work', 'build', 'market', 'granary', 'certificates', 'lodge', 'watch', 'voyages', 'guilds', 'runes', 'board', 'upkeep', 'rentals', 'night', 'hire', 'daycare', 'taxes', 'burning', 'land', 'insurance')


def all_options():
    return tuple(option for part in PARTS for option in import_module(f'Frontier.{part}').OPTIONS)


def defaults():
    return {option.key: option.default for option in all_options()}


def by_key():
    return {option.key: option for option in all_options()}


def read(values):
    """Options typed into the form, checked. What is missing gets its default."""
    chosen = {option.key: _read_one(option, values.get(option.key, option.default), 8) for option in all_options()}
    check(chosen)
    return chosen


def check(chosen):
    """Whether options fit together. Raises OptionError."""
    for part in PARTS:
        checks = getattr(import_module(f'Frontier.{part}'), 'check_options', None)
        if checks:
            checks(chosen)  # raises OptionError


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
