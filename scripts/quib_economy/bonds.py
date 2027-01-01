"""A year of town bonds, with the game's own rules (bonds.py), taxes that come in each day, and a budget that spends them.

    python scripts/quib_economy/bonds.py
    python scripts/quib_economy/bonds.py --weeks 52 --taxes 1000 --spend 90 --shock 26 --shock-percent 40

Taxes are made up here: the budget of the town (taxes and votes) is its own part of the game. Each week the budget spends
--spend percent of what the treasury holds after bonds were paid. Lenders lend what they have spare when a bond pays more than
the Quibery sells its own for. From week --shock on, taxes fall to --shock-percent of what they were, to see what happens when a
town can't pay. A trader buys from the Quibery and sells back every day, to see whether that gains anything.

It prints each four weeks: taxes, what the town owes and may owe, what it is behind with, the reference rate, the reserve of the
Quibery and the bonds that it holds. At the end: what lenders and the trader gained, and whether a bond was ever not paid in full.
"""
import argparse
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from world import COIN, DAY, SATS, World  # noqa: E402

from unittest.mock import patch  # noqa: E402

from Frontier import bonds  # noqa: E402
from Frontier.clock import WEEK  # noqa: E402
from Frontier.models import TownBond  # noqa: E402
from Frontier.turn import take_turn  # noqa: E402


def run(args):
    options = {'bond_limit_weeks': args.limit, 'bond_base_rate': args.rate, 'quibery_band': args.band, 'quibery_daily': args.daily}
    taxes_paid, trades = [], []  # (time, sats)

    def weekly(turn):
        return sum(sats for at, sats in taxes_paid if at > turn.now - 4 * WEEK) // 4

    def traded(turn):
        return sum(sats for at, sats in trades if at > turn.now - DAY)
    with World(seed=args.seed, options=options) as world, patch.object(bonds, 'weekly_taxes', weekly), patch.object(bonds, '_traded_today', traded):
        lenders = [world.player(coin=args.savings) for _ in range(args.lenders)]
        taxpayer = world.player(coin=args.taxes * (args.weeks + 8) * 2)
        trader = world.player(coin=args.savings)
        with take_turn(world.land, deed=('fund', {})) as turn:
            turn.arrive(bonds.QUIBERY, COIN, args.reserve * SATS)
            turn.note('fund')
        start = {one.pk: world.has(one) for one in lenders + [trader]}
        start_reserve = args.reserve * SATS
        behind_at_most, late_weeks = 0, 0
        for day in range(args.weeks * 7):
            week = day // 7
            share = args.shock_percent / 100 if args.shock and week >= args.shock else 1
            sats = int(args.taxes * SATS * share / 7)
            with take_turn(world.land, taxpayer, world.time, deed=('tax', {})) as turn:
                turn.move(turn.me, bonds.TREASURY, COIN, sats)
                turn.note('tax')
            taxes_paid.append((world.time, sats))
            world.wait(DAY)
            if day % 7 == 6:
                with take_turn(world.land, deed=('budget', {})) as turn:
                    turn.move(bonds.TREASURY, 'chest', COIN, turn.balance(bonds.TREASURY) * args.spend // 100)
                    turn.note('budget')
            with world.reading() as turn:
                sells_at, behind = bonds._sells_at(turn), sum(bond.owed for bond in TownBond.objects.filter(land=world.land, owed__gt=0))
            behind_at_most = max(behind_at_most, behind)
            late_weeks += bool(behind) and day % 7 == 6
            for one in lenders:
                with world.reading(one) as turn:
                    terms = bonds._terms(turn)
                    has = turn.balance(one.owner)
                term = world.random.choice(terms) if terms else None
                if term and bonds._bp(Decimal(term['rate'])) > sells_at:
                    amount = min(has // SATS // 4, int(float(term['most'])))
                    if amount >= 10:
                        world.tries(one, 'buy_bond', amount=str(amount), weeks=term['weeks'])
            # The trader buys the cheapest bond of the Quibery and sells it back at once.
            with world.reading(trader) as turn:
                held = list(bonds._held(turn)[:1])
            if held:
                before = world.has(trader)
                if world.tries(trader, 'buy_quibery_bond', bond=held[0].pk):
                    trades.append((world.time, before - world.has(trader)))
                    world.tries(trader, 'sell_bond', bond=held[0].pk)
            # Now and then a lender sells to the Quibery.
            for one in lenders:
                if world.random.random() < 0.02:
                    mine = list(TownBond.objects.filter(holder=one, status=TownBond.HERE, owed=0)[:1])
                    if mine:
                        with world.reading(one) as turn:
                            price = bonds.price_at(turn, mine[0], bonds._buys_at(turn, mine[0]))
                        if world.tries(one, 'sell_bond', bond=mine[0].pk):
                            trades.append((world.time, price))
            if day % 28 == 27:
                with world.reading() as turn:
                    held_face = sum(bond.face for bond in bonds._held(turn))
                    print(f'week {week + 1:3}: taxes {bonds.plain(bonds.weekly_taxes(turn)):>10} a week, owes {bonds.plain(bonds.owes(world.land)):>10} '
                          f'of {bonds.plain(bonds.most(turn)):>10}, behind {bonds.plain(behind):>8}, rate {bonds._percent(bonds.reference(turn))}%, '
                          f'Quibery {bonds.plain(turn.balance(bonds.QUIBERY)):>9} + bonds {bonds.plain(held_face):>8}')
        # Let the last bonds run out, with taxes as they are.
        for _day in range(53 * 7):
            with take_turn(world.land, taxpayer, world.time, deed=('tax', {})) as turn:
                turn.move(turn.me, bonds.TREASURY, COIN, min(turn.balance(turn.me), int(args.taxes * SATS * share / 7)))
                turn.note('tax')
            world.wait(DAY)
        world.check()
        sold = TownBond.objects.filter(land=world.land)
        unpaid = [bond for bond in sold if bond.owed or bond.due_count < bond.weeks]
        gained = defaultdict(int)
        for one in lenders:
            gained['lenders'] += world.has(one) - start[one.pk]
        with world.reading() as turn:
            reserve = turn.balance(bonds.QUIBERY) + sum(bonds.left_to_pay(bond) for bond in bonds._held(turn))
        print(f'\n{sold.count()} bonds sold for {bonds.plain(sum(bond.face for bond in sold))}. Lenders gained {bonds.plain(gained["lenders"])} in all.')
        print(f'Most that the town was ever behind: {bonds.plain(behind_at_most)}, in {late_weeks} of {args.weeks} weeks.')
        print(f'Not paid in full a year after the end: {len(unpaid)} bonds.')
        print(f'The trader gained {bonds.plain(world.has(trader) - start[trader.pk])} by buying from the Quibery and selling back.')
        print(f'The Quibery started with {bonds.plain(start_reserve)} and has {bonds.plain(reserve)} with what its bonds still pay.')
        print('Refused:', dict(world.refused) or 'nothing')
        return {'unpaid': len(unpaid), 'trader': world.has(trader) - start[trader.pk], 'behind': behind_at_most}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--weeks', type=int, default=52)
    parser.add_argument('--taxes', type=int, default=1000, help='coins of taxes a week')
    parser.add_argument('--spend', type=int, default=90, help='percent of the treasury that the budget spends each week')
    parser.add_argument('--shock', type=int, default=26, help='the week from which taxes fall, 0 for never')
    parser.add_argument('--shock-percent', type=int, default=40)
    parser.add_argument('--lenders', type=int, default=20)
    parser.add_argument('--savings', type=int, default=5000, help='coins that each lender has')
    parser.add_argument('--reserve', type=int, default=20_000, help='coins that admins give the Quibery')
    parser.add_argument('--limit', type=int, default=26)
    parser.add_argument('--rate', default='4')
    parser.add_argument('--band', default='0.5')
    parser.add_argument('--daily', type=int, default=5)
    parser.add_argument('--seed', type=int, default=1)
    run(parser.parse_args())


if __name__ == '__main__':
    main()
