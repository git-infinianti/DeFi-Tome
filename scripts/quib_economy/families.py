"""Quib families and retirement: whether eggs of two quibs flood the game, and whether retirement burns enough to balance them.

    python scripts/quib_economy/families.py [--seed 1] [--years 3] [--players 300]

The rules are the site's own wherever they need no database: the options (Quibloom/options.py), the chances of an egg
(draw.family_chances), the earning power of each level (rewards.average) and the price of an egg, which mirrors
families.price. How players behave is made up, and every such number is named below, so it can be changed and run again.

A price of the coin is an assumption too: nothing in the game sets one.
"""
import argparse
from collections import Counter
from random import Random

from world import start_django

start_django()

from Chain.chain import ISSUE_COSTS  # noqa: E402
from Quibloom import draw, options, rewards  # noqa: E402

SATS = 100_000_000
VALUES = options.defaults()
CHANCES = draw.chances(VALUES)
QUIB_EVR = ISSUE_COSTS['unique'][1] / SATS
LEVELS = range(len(CHANCES))

# Made up: how players behave. Per day, unless it says otherwise.
NEW_QUIBS = 0.02          # plain new quibs per player
LEAVES = 0.0015           # chance that a quib in play leaves for good from neglect or unpaid upkeep
REROLLS = 0.002           # chance that a player burns their quib for a new one
WANTS_EGG = 0.01          # chance that a player with two parents that can have an egg pays for one
RETIRES = 0.004           # chance that a quib that can retire does, about 1 in 250 days
BURNS_IT = 0.6            # part of those that are burned for the reward rather than kept


def price(eggs_before):
    """What an egg costs, in EVR (with the 5 that Evrmore destroys) and in the coin. Mirrors families.price."""
    step = 2 ** eggs_before
    return float(VALUES['family_evr']) * step + QUIB_EVR, float(VALUES['family_coin']) * step


def average_power(chances):
    return sum(chance * float(rewards.average(VALUES, level)) for level, chance in enumerate(chances)) / 100


def draw_level(random, chances):
    number = random.randrange(100)
    for level, chance in enumerate(chances):
        if number < chance:
            return level
        number -= chance
    return 0


def show_eggs():
    print('\n== What an egg of two quibs is worth next to a plain new quib (usual options)')
    plain = average_power(CHANCES)
    print(f'A plain quib costs {QUIB_EVR:g} EVR and earns {plain:.0f}% on average. Its chances: {CHANCES}.')
    print('parents                     chances                 earns   more than plain   first egg costs')
    evr, coin = price(0)
    for pair in ((0, 0), (1, 0), (2, 2), (3, 2), (3, 3), (4, 4)):
        chances = draw.family_chances(CHANCES, list(pair))
        power = average_power(chances)
        names = ' + '.join(('common', 'uncommon', 'rare', 'epic', 'ultra')[level] for level in pair)
        print(f'{names:27} {str(chances):23} {power:5.0f}%  {power - plain:+8.0f} points   {evr:g} EVR + {coin:,.0f} coins')
    print('Each egg that the parents already had doubles the price: '
          + ', '.join(f'{price(n)[0]:g} EVR + {price(n)[1]:,.0f}' for n in range(4)) + '.')


def population(random, players, days):
    """Quibs born and gone over the years, with families and retirement as above."""
    # Each quib: [level, day it was made, eggs it had, day of its last egg, where: 'play' or 'wallet']
    quibs, born, gone, burned_coins, evr_in = [], Counter(), Counter(), 0.0, 0.0
    for player in range(players):
        quibs.append([draw_level(random, CHANCES), -random.randrange(400), 0, -999, 'play', player])
    rest, most, retire_after = VALUES['family_rest_days'], VALUES['family_eggs_most'], VALUES['retire_days']
    report = []
    for day in range(days):
        for _ in range(sum(random.random() < NEW_QUIBS for _player in range(players))):
            quibs.append([draw_level(random, CHANCES), day, 0, -999, 'wallet', random.randrange(players)])
            born['plain'] += 1
        kept = []
        for quib in quibs:
            level, made, eggs, last, where, owner = quib
            if where == 'play' and random.random() < LEAVES + REROLLS:
                gone['left or rerolled'] += 1
                continue
            if day - made >= retire_after and random.random() < RETIRES:
                gone['retired, burned' if random.random() < BURNS_IT else 'retired, kept'] += 1
                continue
            kept.append(quib)
        quibs = kept
        by_owner = {}
        for quib in quibs:
            if quib[2] < most and day - quib[3] >= rest and day - quib[1] > 3:
                by_owner.setdefault(quib[5], []).append(quib)
        for owner, ready in by_owner.items():
            if len(ready) < 2 or random.random() >= WANTS_EGG:
                continue
            first, second = random.sample(ready, 2)
            evr, coin = price(first[2] + second[2])
            chances = draw.family_chances(CHANCES, [first[0], second[0]])
            quibs.append([draw_level(random, chances), day, 0, -999, 'play', owner])
            for parent in (first, second):
                parent[2], parent[3] = parent[2] + 1, day
            born['family'] += 1
            burned_coins += coin * float(VALUES['family_burn_percent']) / 100
            evr_in += evr - QUIB_EVR
        if day % 90 == 89:
            report.append((day + 1, len(quibs), born['plain'], born['family'], sum(gone.values()), gone['retired, burned'] + gone['retired, kept']))
    return quibs, born, gone, burned_coins, evr_in, report


def show_population(random, players, days):
    print(f'\n== {players} players for {days} days: quibs made and gone (behaviour made up, see the top of this file)')
    quibs, born, gone, burned, evr_in, report = population(random, players, days)
    print('day   quibs  plain made  eggs of two  gone  of them retired')
    for line in report:
        print('{:4} {:6} {:11} {:12} {:5} {:16}'.format(*line))
    print(f'Made: {born["plain"]} plain, {born["family"]} eggs of two. Gone: ' + ', '.join(f'{count} {why}' for why, count in gone.items()) + '.')
    print(f'Families destroyed {burned:,.0f} coins and paid {evr_in:,.0f} EVR into interest funds.')
    levels = Counter(quib[0] for quib in quibs)
    print('Levels now: ' + ', '.join(f'{("common", "uncommon", "rare", "epic", "ultra")[level]} {levels[level]}' for level in LEVELS) + '.')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--years', type=int, default=3)
    parser.add_argument('--players', type=int, default=300)
    args = parser.parse_args()
    random = Random(args.seed)
    show_eggs()
    show_population(random, args.players, args.years * 365)


if __name__ == '__main__':
    main()
