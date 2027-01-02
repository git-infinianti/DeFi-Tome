"""How much a reward is worth: what an admin set for it, times the power of the quib, less two kinds of damping.

    reward = base x power of the quib x today's damping x pace of the fund

Power: each quib has its own, fixed for life. Its luck follows from what is recorded about its draw, and the
options of the game it plays in say how much that is at each level of rarity.
Damping: the more a player earned on a day (UTC), the less each further reward of that day pays. It counts what
was earned before power and pace, so it slows everyone in the same way, and another quib does not start it again.
Pace: how full the fund is, see fund.py.

All of it is whole numbers and exact fractions, so a check of a proof always gets the same satoshis.
"""
from fractions import Fraction

from . import draw
from .rules import RARITIES

SATS = 100_000_000
# Power and pace are counted in hundredths of a percent.
FULL = 10_000
LUCKIEST = 9_999
KEYS = ('common', 'uncommon', 'rare', 'epic', 'ultra')
# After this many steps down it stays as it is.
MOST_STEPS = 20


# The power of a quib

def rolls(rarity):
    """The rarer, the more rolls, of which the best one counts. That is what favours the top."""
    return rarity + 1


def luck(secret, word, asset, rarity):
    """0 to LUCKIEST. The draw of the look does not use these numbers, so it says nothing about the luck."""
    chance = draw._Chance(f'{secret}:{word}:{asset}:power')
    return max(chance.below(LUCKIEST + 1) for _roll in range(rolls(rarity)))


def span(values, rarity):
    """The least and the most power of a level in a game, in percent."""
    return values[f'power_low_{KEYS[rarity]}'], values[f'power_high_{KEYS[rarity]}']


def power(values, rarity, its_luck):
    low, high = span(values, rarity)
    return low * 100 + (high - low) * 100 * its_luck // LUCKIEST


def power_of(quib, values=None):
    """What a drawn quib earns in its game, or in one with other options."""
    values = quib.garden.rules if values is None else values
    if quib.rarity is None or not has_power(values):
        return FULL
    return power(values, quib.rarity, luck(quib.secret, quib.word, quib.asset, quib.rarity))


def has_power(values):
    """Not in a game from before there was any."""
    return any(side != 100 for rarity in range(len(RARITIES)) for side in span(values, rarity))


def average(values, rarity):
    """The mean power of a level, in percent. The best of n even rolls is n / (n + 1) of the way up on average."""
    low, high = span(values, rarity)
    return low + (high - low) * Fraction(rolls(rarity), rolls(rarity) + 1)


def average_quib(values):
    """The mean power of a new quib, in percent."""
    chances = draw.chances(values)
    return sum(chance * average(values, rarity) for rarity, chance in enumerate(chances)) / 100


def best_quib(values):
    """The most that any quib can have, in percent."""
    chances = draw.chances(values)
    return max(span(values, rarity)[1] for rarity, chance in enumerate(chances) if chance)


# What is recorded about it, for a proof

def record(quib, chances):
    """What the power of a quib follows from. All of it can be read in its asset too."""
    block = quib.draw_block if quib.catalogue_version >= 2 else None
    if quib.catalogue_version >= 2 and not draw.valid_block(block):
        raise ValueError('the confirmed block of its draw is missing or invalid')
    turn = next((n for n in range(1000) if _level(quib.secret, quib.word, quib.asset, n, chances, block=block) == quib.rarity), 0)
    found = {'commitment': quib.commitment, 'secret': quib.secret, 'word': quib.word, 'turn': turn, 'chances': chances}
    if block is not None:
        found.update(catalogue_version=quib.catalogue_version, block=block)
    return found


def _level(secret, word, asset, turn, chances, *, block=None):
    """The first thing that a draw decides. It does not depend on the lists of things to wear."""
    return draw._level(draw._Chance(draw.draw_seed(secret, word, asset, turn, block)).below(100), chances)


def check_record(found, asset):
    """(rarity, luck) of a quib from its record. Raises ValueError when the record cannot be right."""
    version = found.get('catalogue_version', 1)
    block = found.get('block')
    if type(version) is not int or version not in (1, 2):
        raise ValueError('its catalogue version cannot be read')
    if (version >= 2 and not draw.valid_block(block)) or (version == 1 and block is not None):
        raise ValueError('the confirmed block of its draw cannot be read')
    if draw.commitment(found['secret'], block=block) != found['commitment']:
        raise ValueError('its secret or block is not the one that was fixed before the draw')
    if asset.split('#QUIB-', 1)[1] not in draw.asset_codes(found['commitment']):
        raise ValueError('its name does not come from its draw')
    chances, turn = found['chances'], found['turn']
    if len(chances) != len(RARITIES) or any(type(n) is not int or n < 0 for n in chances) or sum(chances) != 100:
        raise ValueError('the chances of its draw do not add up to 100')
    if type(turn) is not int or turn < 0:
        raise ValueError('its draw cannot be read')
    rarity = _level(found['secret'], found['word'], asset, turn, chances, block=block)
    return rarity, luck(found['secret'], found['word'], asset, rarity)


# Damping

def rate(values, used):
    """What the next reward of a day pays, as a Fraction, when `used` satoshis were earned that day before."""
    band = int(values['damp_after'] * SATS)
    return Fraction(100 - values['damp_percent'], 100) ** min(used // band, MOST_STEPS) if band else Fraction(1)


def damped(values, used, base):
    """What is left of `base` satoshis, for someone who earned `used` earlier that day."""
    band, left = int(values['damp_after'] * SATS), Fraction(0)
    if not values['damp_percent'] or not band:
        return Fraction(base)
    while base > 0:
        step = used // band
        part = base if step >= MOST_STEPS else min(base, (step + 1) * band - used)
        left += part * rate(values, used)
        used, base = used + part, base - part
    return left


def worth(values, used, base, its_power, pace):
    """The satoshis that a reward of `base` satoshis pays."""
    return int(damped(values, used, base) * its_power * pace / (FULL * FULL))


def full_day(values):
    """Satoshis for a day with all that can be earned, before power. The bonus for growing up is not in it."""
    base = int((24 * values['care_per_hour'] + values['per_catch'] * values['catches_per_day']) * SATS)
    return int(damped(values, 0, base))

