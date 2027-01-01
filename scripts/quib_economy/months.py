"""Months of ordinary play in a town, with the game's own rules (see world.py).

    python scripts/quib_economy/months.py --days 90 --players 300
    python scripts/quib_economy/months.py --players 60 --strong 4 --set food_percent=25 --set gather_berry=0.4

--strong 4 makes each quib count as four, so that fewer players move as much as many would, and it runs faster.
It prints what matters every ten days, and at the end what each kind of player earned.
"""
import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from world import COIN, DAY, GOODS, HOUR, SATS, World  # noqa: E402

from Frontier import build, land, work  # noqa: E402
from Frontier.models import Loan, Plot, Resident, Weather  # noqa: E402

# kind -> (part of all players in percent, hours between two visits, hours of a trip, feeds its quibs)
KINDS = {
    'daily': (30, 24, 8, True), 'daily, hungry': (10, 24, 8, False), 'often': (25, 8, 8, True), 'often, hungry': (5, 8, 8, False),
    'program': (5, 4, 4, True), 'guard': (8, 24, 0, True), 'scout': (4, 4, 0, True), 'sailor': (3, 24, 0, True), 'only the helper': (10, 24, 8, True),
}


def plan(players):
    """A kind for each player, in the order in which they come."""
    left = {kind: players * part / 100 for kind, (part, *_rest) in KINDS.items()}
    found = []
    while len(found) < players:
        kind = max(left, key=lambda one: left[one] / KINDS[one][0])
        left[kind] -= 1
        found.append(kind)
    return found


class Life:
    COINS = 50  # what somebody comes with
    HORIZON = 45  # days of what a plot brings that a player would pay for it

    def __init__(self, world, args):
        self.world, self.args, self.random = world, args, world.random
        self.people, self.value_at_start = [], {}
        self.has_food = 'food_percent' in world.land.rules and world.land.rules['food_percent'] > 0
        self.has_wear = world.land.rules.get('wear_hours', 0) > 0
        self.tools = [build.CART, *([build.TOOLS] if hasattr(build, 'TOOLS') else [])]
        self.has_land = bool(world.land.rules.get('land'))
        # Land: player id -> coins that the plots brought them more, and what they paid for plots and got for them.
        self.from_land = defaultdict(float)

    def arrive(self, kind, quibs):
        world = self.world
        # Where players start from a grown quib there is no free helper, and they come with one quib of their own.
        alone = 0 if world.land.rules['helper_power'] and not world.land.rules['start_grown'] else 1
        one = world.newcomer(alone if kind == 'only the helper' else quibs, coin=self.COINS)
        one.kind, one.came = kind, world.day
        one.quibs = [(quib.pk, quib.talent, quib.power * self.args.strong) for quib in one.residents.filter(quib__isnull=False)]
        if self.args.strong > 1:
            for pk, _talent, power in one.quibs:
                one.residents.filter(pk=pk).update(power=power)
        one.helper = one.residents.filter(quib=None).values_list('pk', flat=True).first()
        one.next = self.random.randrange(KINDS[kind][1])
        self.people.append(one)

    # What anybody can see at a glance
    def look_around(self):
        world = self.world
        day, half = world.time // DAY, world.time % DAY // work.HALF_DAY
        secret = Weather.objects.filter(land=world.land, day=day).values_list('secret', flat=True).first()
        rules = world.land.rules
        percent = {work.CALM: 100, work.BLOOM: rules['bloom_percent'], work.SHORTAGE: rules['shortage_percent']}
        self.prices = {good: world.price(good) for good in GOODS}
        wild = world.accounts()['wild']
        self.worth = {
            good: self.prices[good] * wild[good] * float(rules[f'gather_{good}']) * float(work.specialty.factor(rules, good))
            * (percent[work.condition(secret, half, good)] if secret else 100) for good in GOODS}

    def best(self, talent, owns=()):
        more = 1 + self.world.land.rules.get('land_percent', 0) / 100
        return max(GOODS, key=lambda good: self.worth[good] * (1.25 if good == talent else 1) * (more if good in owns else 1) * self.random.uniform(0.9, 1.1))

    def owns(self, one):
        return set(Plot.objects.filter(land=self.world.land, owner=one).values_list('good', flat=True)) if self.has_land else set()

    def land(self, one):
        """Buy a plot where it brings its price back within HORIZON days, and now and then say again what it is worth."""
        _part, every, hours, _feeds = KINDS[one.kind]
        if not self.has_land or not one.quibs or not hours or self.random.random() > 0.3:
            return
        world, rules = self.world, self.world.land.rules
        if not hasattr(one, 'thrift'):
            one.thrift = self.random.uniform(0.5, 1.0)  # how much of what a plot is worth to them they say it is worth
        owns, more = self.owns(one), rules['land_percent'] / 100
        with world.reading(one) as turn:
            look, prices = work.Outlook(turn), {good: world.price(good) for good in GOODS}
            quibs = list(Resident.objects.filter(pk__in=[pk for pk, *_rest in one.quibs]))
            # Coins a day that a plot brings in each region, for the quibs as they gather now.
            brings = {good: sum(look.hauls(quib, good, 8)[0] / (1 + more if good in owns else 1) for quib in quibs) / 8 * hours * 24 / every
                      / SATS * prices[good] * more for good in GOODS}
            plots = list(Plot.objects.filter(land=world.land).select_related('owner'))
            costs = {plot.pk: land.price_of(turn, plot) for plot in plots}
        good = max(GOODS, key=lambda one_good: brings[one_good])
        worth = brings[good] * self.HORIZON * SATS
        has = self.purse(one)[COIN]
        for plot in plots:
            if plot.owner_id == one.pk and self.random.random() < every / 168:
                world.tries(one, 'land_value', plot=plot.pk, value=f'{max(land.least(rules), min(land.most(rules), int(worth * one.thrift))) / SATS:.8f}')
        if good in owns or len(owns) >= rules['most_plots']:
            return
        here = [plot for plot in plots if plot.good == good and plot.owner_id != one.pk and (plot.changed_at is None or plot.changed_at + DAY <= world.time)]
        if not here:
            return
        plot = min(here, key=lambda each: costs[each.pk])
        price = costs[plot.pk]
        value = max(price, land.least(rules), min(land.most(rules), int(worth * one.thrift)))
        if price > worth or has < price + land.day_tax(rules, value) + 20 * SATS:
            return
        if world.tries(one, 'land_buy', plot=plot.pk, value=f'{value / SATS:.8f}'):
            one.plot_spent = getattr(one, 'plot_spent', 0) + price

    def purse(self, one):
        found = dict(self.world.land.accounts.filter(owner=one.owner).values_list('unit', 'sats'))
        return {unit: found.get(unit, 0) for unit in (COIN, *GOODS)}

    def get(self, one, good, sats):
        """Buy what is missing, with a little to spare."""
        coins = int(sats * self.prices[good] * 1.03) + 1000
        self.world.tries(one, 'trade', good=good, side='buy', amount=f'{coins / SATS:.8f}', least='0.00000001')

    def feed(self, one):
        if not self.has_food or not KINDS[one.kind][3] or not one.quibs:
            return
        from Frontier import upkeep
        world = self.world
        with world.reading(one) as turn:
            eaters = [quib for quib in upkeep._eaters(turn) if quib.job not in upkeep.FED_THERE and upkeep._fed_until(turn, quib) < world.time + DAY]
            meals = upkeep._meals(turn, eaters)
            cost = sum(upkeep._cost(turn, quib, meals[quib.pk], 1) for quib in eaters)
        if not eaters:
            return
        short = cost - self.purse(one)['berry']
        if short > 0:
            self.get(one, 'berry', short)
        world.tries(one, 'feed', residents='all', days=1)

    def insure(self, one):
        """Half of those who gather are careful: they insure what their trips needed last week, for a week, once their cover runs low."""
        from django.db.models import Sum
        from Frontier.models import Cover, Policy
        world = self.world
        if not world.land.rules.get('insurance') or one.pk % 2 or not KINDS[one.kind][2]:
            return
        week = Cover.objects.filter(settler=one, began__gt=world.time - 7 * DAY).aggregate(needs=Sum('needs'))['needs'] or 0
        policies = Policy.objects.filter(settler=one, ends__gt=world.time + DAY)
        if not week or policies.filter(starts__gt=world.time).exists() or sum(p.value - p.used for p in policies) > week // 3:
            return
        world.tries(one, 'insure', value=f'{week / SATS:.8f}', days=7)

    def repair(self, one):
        if not self.has_wear or not any(one.buildings.values()) or self.random.random() > 0.1:
            return
        from Frontier import upkeep
        with self.world.reading(one) as turn:
            price = upkeep._sum(upkeep._repairs(turn, upkeep._worn(turn)).values())
        has = self.purse(one)
        for good, sats in price.items():
            if sats > has[good]:
                self.get(one, good, sats - has[good])
        self.world.tries(one, 'repair', what='all')

    def build(self, one):
        """What pays for itself in about two months."""
        if not one.quibs or self.random.random() > 0.15:
            return
        one.refresh_from_db()
        what = min(self.tools, key=lambda tool: build.level(one, tool))
        if build.level(one, what) >= 5:
            return
        cost = build.price(self.world.land, build.level(one, what))
        coins = sum(sats * (1 if unit == COIN else self.prices[unit]) for unit, sats in cost.items()) / SATS
        if coins > one.earns * 0.08 * 60:
            return
        has = self.purse(one)
        if has[COIN] / SATS < coins * 1.3:
            return
        for good in ('timber', 'crystal'):
            if cost[good] > has[good]:
                self.get(one, good, cost[good] - has[good])
        if self.world.tries(one, 'build', what=what):
            one.refresh_from_db()

    def sell(self, one):
        has = self.purse(one)
        for good in GOODS:
            keep = has[good] // 10 if self.random.random() < 0.5 else 0
            if (has[good] - keep) * self.prices[good] > SATS / 20:
                self.world.tries(one, 'trade', good=good, side='sell', amount=f'{(has[good] - keep) / SATS:.8f}', least='0.00000001')

    def spend(self, one):
        """Once a week some save, and some take coins home."""
        coins = self.purse(one)[COIN] // 2
        if coins < SATS * 10 or self.random.random() > KINDS[one.kind][1] / 168:
            return
        if one.pk % 3 == 0:
            self.world.tries(one, 'save', amount=f'{coins / SATS:.8f}')
        elif one.pk % 3 == 1:
            self.world.take_out(one, COIN, coins // 100 * 100)

    def visit(self, one):
        world, kind = self.world, one.kind
        _part, every, hours, _feeds = KINDS[kind]
        one.next += every
        if not hasattr(one, 'earns'):
            one.earns = 0
        world.tries(one, 'collect_all')
        self.feed(one)
        if kind == 'guard':
            for pk, _talent, _power in one.quibs:
                world.tries(one, 'guard', resident=pk)
            world.tries(one, 'collect_wages')
        elif kind == 'scout':
            for pk, _talent, _power in one.quibs:
                world.tries(one, 'scout', resident=pk, prices={good: f'{price:.8f}' for good, price in self.prices.items()})
        elif kind == 'sailor' and one.quibs:
            done = world.tries(one, 'voyage_open', route='near', coins='50', residents=[pk for pk, _talent, _power in one.quibs])
            if done is None:
                world.tries(one, 'voyage_open', route='near', residents=[])
        else:
            owns = self.owns(one)
            more = self.world.land.rules.get('land_percent', 0)
            for pk, talent, _power in one.quibs:
                good = self.best(talent, owns)
                sent = world.tries(one, 'gather', resident=pk, good=good, hours=hours)
                if sent and good in owns:
                    self.from_land[one.pk] += float(sent['sats']) * more / (100 + more) * self.prices[good]
        if one.helper:
            world.tries(one, 'gather', resident=one.helper, good=self.best('berry'), hours=8)
        self.insure(one)
        self.repair(one)
        self.build(one)
        self.sell(one)
        self.land(one)
        self.spend(one)

    def hour(self):
        self.world.wait(HOUR)
        self.look_around()
        now = int(self.world.day * 24)
        for one in self.people:
            if one.next <= now:
                self.visit(one)
        if now % 24 == 0:
            for one in self.people:
                one.earns = self.net(one) / max(1, self.world.day - one.came)

    def net(self, one):
        """In coins, with what it took home and its savings, less what it came with."""
        has, taken = self.purse(one), -self.world.of_player[one.pk, 'out', COIN]
        saved = -self.world.of_player[one.pk, 'save', COIN]
        return (has[COIN] + taken + saved) / SATS - self.COINS + sum(has[good] * self.prices[good] for good in GOODS) / SATS

    def report(self):
        found, land = self.world.accounts(), self.world.land
        goods = {good: sum(has.get(good, 0) for owner, has in found.items() if owner.partition(':')[0] in ('stall', 'settler')) for good in GOODS}
        mine = [has.get(COIN, 0) / SATS for owner, has in found.items() if owner.startswith('settler:')]
        return {
            'day': round(self.world.day), 'price': {good: round(self.prices[good], 5) for good in GOODS},
            'goods with people': {good: f'{goods[good] / (goods[good] + found["wild"].get(good, 0)):.0%}' for good in GOODS},
            'chest': round(found['chest'].get(COIN, 0) / SATS), 'burned': round(found.get('burned', {}).get(COIN, 0) / SATS),
            'with players': round(sum(mine)),
            'taken home': round(sum(-sats for (_pk, kind, unit), sats in self.world.of_player.items() if kind == 'out' and unit == COIN) / SATS),
            'idle savings': round(found['granary'].get(COIN, 0) / SATS), 'loans': Loan.objects.filter(land=land, status__in=Loan.RUNNING).count(),
            **self.land_report(),
            **({'taxes': self.taxes(found)} if land.rules.get('taxes') else {}),
            **({'insurance': self.insurance()} if land.rules.get('insurance') else {}),
        }

    def taxes(self, found):
        """What taxes brought in so far, what the lines of the budget hold, and the public works."""
        from Frontier.models import Budget, TaxPaid, Works
        land = self.world.land
        budget = Budget.objects.filter(land=land, is_over=False).first()
        return {
            'paid': round(sum(TaxPaid.objects.filter(budget__land=land).values_list('sats', flat=True)) / SATS),
            'treasury': round(found.get('treasury', {}).get(COIN, 0) / SATS),
            'funds': {owner.partition(':')[2]: round(has.get(COIN, 0) / SATS) for owner, has in found.items() if owner.startswith('fund:')},
            'works': dict(Works.objects.filter(land=land).values_list('what', 'level')),
            'rates': budget and [budget.sales_tax / 100, budget.income_tax / 100],
        }

    def land_report(self):
        if not self.has_land:
            return {}
        world = self.world
        plots = list(Plot.objects.filter(land=world.land))
        owned = [plot for plot in plots if plot.owner_id]
        values = sorted(plot.value / SATS for plot in owned)
        taxed = -sum(sats for (_pk, kind, unit), sats in world.of_player.items() if kind in ('land_tax', 'land_arrears') and unit == COIN) / SATS
        return {'land': {
            'owned': f'{len(owned)} of {len(plots)}', 'owners': len({plot.owner_id for plot in owned}),
            'value': values and {'low': round(values[0], 1), 'middle': round(values[len(values) // 2], 1), 'high': round(values[-1], 1)},
            'bought': world.happened['land_buy'], 'taken back': world.happened['land_taken'],
            'land tax': round(taxed, 1), 'paid to the treasury for plots': round(world.flows['land_buy', 'settler', 'treasury', COIN] / SATS, 1),
            'plots brought': round(sum(self.from_land.values()), 1),
            'treasury': round(world.accounts()['treasury'].get(COIN, 0) / SATS),
        }}

    def insurance(self):
        """The pool: what premiums brought and claims took so far, the rate now and the loss ratio, in coins."""
        from django.db.models import Sum
        from Frontier import insurance
        from Frontier.models import Cover
        flows, world = self.world.flows, self.world
        with world.reading() as turn:
            millionths, ratio, loaded = insurance.rate(turn)
            pool = turn.balance(insurance.POOL)
        asked = Cover.objects.filter(land=world.land).aggregate(asked=Sum('claimed'))['asked'] or 0
        return {
            'pool': round(pool / SATS, 1), 'premiums': round(flows['insure', 'settler', 'insurance', COIN] / SATS, 1),
            'paid': round(flows['insurance_paid', 'insurance', 'settler', COIN] / SATS, 1), 'asked (28 days)': round(asked / SATS, 1),
            'rate %': millionths / 10_000, 'loss ratio %': round(float(ratio) * 100, 2), 'loaded': loaded,
            'policies': self.policies(),
        }

    def policies(self):
        from Frontier.models import Policy
        return Policy.objects.filter(land=self.world.land, ends__gt=self.world.time).count()

    def who_earned(self):
        rows = {}
        for kind in KINDS:
            some = [one for one in self.people if one.kind == kind]
            if some:
                each = [self.net(one) / (self.world.day - one.came) / max(1, sum(power for *_rest, power in one.quibs) / 10_000) for one in some]
                rows[kind] = {'players': len(some), 'coins a day for each average quib': round(statistics.mean(each), 3)}
        return rows


def main():
    read = argparse.ArgumentParser()
    for name, default in (('days', 90), ('players', 300), ('quibs', 2), ('strong', 1), ('seed', 1), ('every', 10), ('supply', 1_000_000)):
        read.add_argument(f'--{name}', type=int, default=default)
    read.add_argument('--set', action='append', default=[])
    args = read.parse_args()
    began = time.time()
    with World(args.seed, dict(one.split('=') for one in args.set), {COIN: args.supply}) as world:
        life, kinds = Life(world, args), plan(args.players)
        print(json.dumps({'run': vars(args), 'specialty': work.specialty.of(world.land.rules)}), flush=True)
        # Half are there from the start, and the others come one by one.
        for kind in kinds[:args.players // 2]:
            life.arrive(kind, args.quibs)
        waiting = kinds[args.players // 2:]
        for hour in range(args.days * 24):
            while waiting and len(life.people) < args.players * (0.5 + hour / (args.days * 24)):
                life.arrive(waiting.pop(0), args.quibs)
            life.hour()
            if (hour + 1) % (24 * args.every) == 0:
                print(json.dumps(life.report()), flush=True)
        world.check()
        print(json.dumps(life.who_earned(), indent=1))
        top = sorted(((kind, source, target, unit, round(sats / SATS)) for (kind, source, target, unit), sats in world.flows.items() if kind not in ('opened', 'collect')),
                     key=lambda row: -row[4] * (1 if row[3] == COIN else 0.05 if row[3] != 'crystal' else 0.25))
        for row in top[:22]:
            print(*row)
        print('refused', dict(sorted(world.refused.items(), key=lambda row: -row[1])[:12]), 'seconds', round(time.time() - began))


if __name__ == '__main__':
    main()
