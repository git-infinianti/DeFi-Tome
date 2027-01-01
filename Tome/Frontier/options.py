"""What an admin chooses when opening a town. Fixed from then on, so that nobody's terms change halfway.

Each part of the game has its options in its own module, as OPTIONS. Amounts of the coin and goods are Decimal in
Python and text in the database.

A part can also have FIXED: options that are no longer for an admin to choose, with the value that every new town gets. Older towns
keep what they stored, so that their records still come out the same. Such as the town helper: towns are run by players' quibs alone.
"""
from importlib import import_module

from Quibloom.options import CHOICE, COIN, EVR, PERCENT, WHOLE, YES_NO, Option, OptionError, _read_one  # noqa: F401

PARTS = ('work', 'build', 'market', 'granary', 'certificates', 'lodge', 'watch', 'voyages', 'guilds', 'runes', 'board', 'upkeep', 'rentals', 'night', 'hire',
         'daycare', 'staff')


def all_options():
    """Every option that a town can have stored, also those that new towns no longer choose."""
    return tuple(option for part in PARTS for option in import_module(f'Frontier.{part}').OPTIONS)


def fixed():
    """key -> the value that every new town gets, for options that an admin no longer chooses."""
    return {key: value for part in PARTS for key, value in getattr(import_module(f'Frontier.{part}'), 'FIXED', {}).items()}


def offered():
    """The options on the form for opening a town."""
    left_out = fixed()
    return tuple(option for option in all_options() if option.key not in left_out)


def defaults():
    return {option.key: option.default for option in all_options()} | fixed()


def read(values, as_before=False):
    """Options typed into the form, checked. What is missing gets its default. Fixed ones get their value, whatever was sent.

    as_before: only for tests that stand for a town that opened before some options were fixed."""
    left_out = {} if as_before else fixed()
    chosen = {option.key: left_out[option.key] if option.key in left_out else _read_one(option, values.get(option.key, option.default), 8)
              for option in all_options()}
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
