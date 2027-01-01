"""What town caretakers (Frontier/staff.py) cost a town and bring it, with the game's own rules (see world.py).

    python scripts/quib_economy/staff.py --days 30 --babies 2 --players-care-from 15

Each day some players bring babies to the daycare and pay for all of their care. Nobody looks after them until --players-care-from,
when players start to give a quib the job. It prints, every 5 days, how many town caretakers work, what the town paid for them, and
what their upkeep brought the chest.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from world import DAY, SATS, World  # noqa: E402

from Frontier import daycare  # noqa: E402
from Frontier.models import COIN, EVR, Resident  # noqa: E402
from Frontier.tests.test_daycare import DaycareCase  # noqa: E402



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--babies', type=int, default=2, help='babies a day')
    parser.add_argument('--players-care-from', type=int, default=15, help='the day from which players give quibs the job')
    parser.add_argument('--seed', type=int, default=1)
    args = parser.parse_args()
    options = {'town_staff': True, 'staff_fund': '0.01', 'helper_power': 0}
    with World(seed=args.seed, options=options) as world:
        world.young = DaycareCase.young.__get__(world)
        world.move = DaycareCase.move.__get__(world)
        fund0, chest0 = world.has('staff'), world.has('chest')
        print(f'opening: staff fund {fund0 / SATS:,.2f} coins, chest {chest0 / SATS:,.2f} coins')
        for day in range(1, args.days + 1):
            for _ in range(args.babies):
                owner = world.player(evr=10)
                baby = world.young(owner)
                world.act(owner, 'daycare_pay', resident=baby.pk, days=daycare.MOST_DAYS)
            if day >= args.players_care_from:
                nurse = world.player()
                quib = world.quib(nurse)
                world.act(nurse, 'daycare_care', resident=quib.pk)
            world.wait(DAY)
            if day % 5 == 0 or day == args.days:
                on = Resident.objects.filter(land=world.land, settler__is_town=True, status=Resident.HERE).count()
                paid = sum(sats for (kind, _s, _t, unit), sats in world.flows.items() if kind in ('staff_hired', 'staff_fed') and unit == COIN)
                hired = Resident.objects.filter(land=world.land, settler__is_town=True).count()
                print(f'day {day:3}: town caretakers {on}, hired {hired}, '
                      f'spent {paid / SATS:,.2f} coins (fund left {world.has("staff") / SATS:,.2f}, chest {world.has("chest") / SATS:,.2f}), '
                      f'upkeep to the chest {world.has("chest", EVR) / SATS:.4f} EVR')


if __name__ == '__main__':
    main()
