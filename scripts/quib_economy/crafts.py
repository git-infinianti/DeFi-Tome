"""What a rune is worth in a new town, against what its goods cost. With the chances and numbers of the game itself.

    python scripts/quib_economy/crafts.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from world import COIN, GOODS, HOUR, SATS, World  # noqa: E402

from Frontier import runes, work  # noqa: E402


def main():
    with World() as world:
        for _ in range(50):  # as many quibs as the town is made for
            anna = world.newcomer(2, coin=100)
        prices = {good: world.price(good) for good in GOODS}
        with world.reading(anna) as turn:
            an_hour = {good: float(work.a_day(turn, good)) / 24 / SATS * prices[good] for good in GOODS}
            goods = sum(float(sats) / SATS * prices[good] for good, sats in runes._goods(turn, 100).items())
        best = max(an_hour.values())
        print(f'An average quib gathers goods for {best:.3f} coins in an hour. Goods for a small rune: {goods:.2f} coins.')
        for key, size in runes.SIZES.items():
            hours = [chance / runes.FULL * level.boost / 100 * level.lasts / HOUR for chance, level in zip(size.odds, runes.LEVELS)]
            lost = size.hours * best
            print(f'{size.name}: costs {goods * size.times:.2f} and {lost:.2f} of work. A rune of Harvest brings {sum(hours) * best:.2f} on an average quib, '
                  f'{sum(hours) * best * 4.58:.2f} on an average ultra rare one. {len(runes.KINDS)} kinds are equally likely.')
        for at, (level, above) in enumerate(zip(runes.LEVELS, runes.LEVELS[1:])):
            one, two = (each.boost / 100 * each.lasts / HOUR * best for each in (level, above))
            print(f'Joining two of level {at}: {2 * one:.2f} and goods for {goods * level.join / 100:.2f} become {two:.2f}')
        assert COIN


if __name__ == '__main__':
    main()
