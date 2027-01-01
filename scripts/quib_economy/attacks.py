"""Attacks on the economy of a town, played with the game's own rules (see world.py). Nothing here touches a network.

    python scripts/quib_economy/attacks.py                    all of them, one after the other
    python scripts/quib_economy/attacks.py scout_faucet pump  only these
    python scripts/quib_economy/attacks.py --seed 2 --set repay_first=100 pump

Each function is one attack and returns a dict: name, profit (coins of the attacker at the end, with goods valued at what the stall really
pays for all of them, less what they brought in), honest (what the same quibs or coins would have earned without the trick), cost,
lost (who lost, and how much), days, verdict ('WORKS', 'fails', 'grief'), and more numbers.
"""
import json
import sys
import time
from math import sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from world import COIN, DAY, GOODS, HOUR, MINUTE, SATS, Resident, World  # noqa: E402

from django.db import IntegrityError, transaction  # noqa: E402

from Frontier import granary, lodge, market, voyages, watch, work  # noqa: E402
from Frontier.models import Cover, Granary, Land, Loan, Report, Sky, Voyage, Weather  # noqa: E402
from Frontier.turn import plain  # noqa: E402

SEED, OPTIONS = 1, {}
TINY = '0.00000001'
ATTACKS = {}


def attack(function):
    ATTACKS[function.__name__] = function
    return function


class Town(World):
    def quib(self, *args, **more):
        """No two quibs may look the same, and now and then the made-up ones do. Then another one."""
        while True:
            try:
                with transaction.atomic():
                    return super().quib(*args, **more)
            except IntegrityError:
                continue


def town(seed=0, **options):
    return Town(seed=SEED + seed, options={**OPTIONS, **options})


def told(name, profit, honest=0.0, cost=0.0, lost='', days=0.0, verdict='', **more):
    return {'name': name, 'profit': round(profit, 2), 'honest': round(honest, 2), 'cost': round(cost, 2), 'lost': lost, 'days': round(days, 2),
            'verdict': verdict, **{key: round(value, 4) if isinstance(value, float) else value for key, value in more.items()}}


# ---------- What things are worth, and what players do ----------
def stalls(world):
    return {good: market._holds(world.land, good) for good in GOODS}


def sells_for(world, goods):
    """good -> satoshis, all sold at once in the stalls as they are now, after fees. In coins."""
    return sum(market.work_out(*market._holds(world.land, good), 'sell', sats, 100)['get'] for good, sats in goods.items() if sats) / SATS


def holds(world, players):
    """Purses of several players together: unit -> satoshis."""
    accounts, found = world.accounts(), dict.fromkeys((COIN, *GOODS), 0)
    for one in players:
        for unit, sats in accounts.get(one.owner, {}).items():
            if unit in found:
                found[unit] += sats
    return found


def worth(world, players):
    has = holds(world, players)
    return has.pop(COIN) / SATS + sells_for(world, has)


def saved(world, players):
    with world.reading() as turn:
        books = granary.Books(turn)
        return sum(granary.coins_for(turn.balance(one.owner, granary.SHARE), books.shares, books.worth) for one in players) / SATS


def quibs_of(player, idle=True):
    found = Resident.objects.filter(settler=player, status=Resident.HERE)
    return list(found.filter(job='').exclude(hold=Resident.FOR_SALE) if idle else found)


def best_good(world, player, one, hours=8):
    with world.reading(player) as turn:
        look = work.Outlook(turn)
        return max(GOODS, key=lambda good: look.hauls(one, good, hours)[0] * market.spot(world.land, good))


def send(world, player, hours=8, good=None):
    for one in quibs_of(player):
        world.tries(player, 'gather', resident=one.pk, good=good or best_good(world, player, one, hours), hours=hours)


def sell_all(world, player, good=None, part=1):
    for one in [good] if good else GOODS:
        sats = int(world.has(player, one) * part)
        if sats > SATS // 100:
            world.tries(player, 'trade', good=one, side='sell', amount=plain(sats), least=TINY)


def wave(world, folk, hours=8, sells=True):
    """Everybody collects, sells and goes out again."""
    for one in folk:
        world.tries(one, 'collect_all')
        if sells:
            sell_all(world, one)
        send(world, one, hours)


def folk(world, count, power=10_000, quibs=1, **purse):
    """Honest players. One strong quib does what several average ones do, and needs fewer steps to simulate."""
    found = []
    for _ in range(count):
        one = world.player(**purse)
        for _ in range(quibs):
            world.quib(one, rarity=1, power=power)
        found.append(one)
    return found


def buy_until(world, player, good, price):
    """Buy until the price is this one. Returns the coins that it took."""
    coins, goods = market._holds(world.land, good)
    amount = min(int(sqrt(price * coins * goods)) - coins, world.has(player))
    if amount < SATS // 100:
        return 0
    world.act(player, 'trade', good=good, side='buy', amount=plain(amount), least=TINY)
    return amount / SATS


def sell_until(world, player, good, price):
    coins, goods = market._holds(world.land, good)
    amount = min(int(sqrt(coins * goods / price)) - goods, world.has(player, good))
    if amount > 0:
        world.act(player, 'trade', good=good, side='sell', amount=plain(amount), least=TINY)


def give_all(world, source, target, units=(COIN, *GOODS)):
    for unit in units:
        sats = world.has(source, unit)
        if sats:
            world.act(source, 'give', player=target.pk, what=unit, amount=plain(sats))


def debts(world, whose=None):
    with world.reading() as turn:
        books = granary.Books(turn)
        loans = Loan.objects.filter(land=world.land, status__in=Loan.RUNNING)
        return sum(books.owed(one) for one in (loans.filter(settler__in=whose) if whose else loans)) / SATS


# ---------- 1. Many accounts with only the free helper ----------
def _helpers(accounts, days=2, seed=0):
    with town(seed) as world:
        others, newcomers = folk(world, 15, 40_000), [world.player(helper=True) for _ in range(5)]
        sybils = [world.player(helper=True) for _ in range(accounts)]
        for step in range(days * 3):
            wave(world, others)
            wave(world, newcomers)
            for one in sybils:
                world.tries(one, 'collect_all')
            for one in sybils:
                helper = quibs_of(one)[0]
                if one is sybils[0]:
                    good = best_good(world, one, helper)
                world.tries(one, 'gather', resident=helper.pk, good=good, hours=8)
            counted = sum(one.job_data.get('_power', 0) for one in Resident.objects.filter(settler__in=sybils)) / 100_000
            world.wait(8 * HOUR)
        for one in (*newcomers, *sybils, *others):
            world.tries(one, 'collect_all')
        return worth(world, sybils) / days, worth(world, newcomers) / 5 / days, worth(world, others) / 15 / days, counted


@attack
def helpers():
    """10, 100 and 400 accounts with nothing but the free helper, next to 60 average quibs and 5 honest newcomers."""
    alone = _helpers(0)
    rows = {count: _helpers(count) for count in (10, 100, 400)}
    top = rows[400]
    return told(
        'helpers', top[0], alone[1], lost=f'honest newcomers with only a helper: {alone[1]:.2f} -> {top[1]:.2f} coins a day', days=1,
        verdict='WORKS' if top[0] > 100 else 'fails', a_day={count: round(row[0], 1) for count, row in rows.items()},
        newcomer_a_day={0: round(alone[1], 2), **{count: round(row[1], 2) for count, row in rows.items()}},
        counts_as_part_of_the_limit={count: round(row[3], 2) for count, row in rows.items()})


# ---------- 2. Borrow and never pay back ----------
def _default(quibs, rarity, days=33, buyers=False, seed=0):
    with town(seed) as world:
        main, saver, accounts = world.player(), world.player(coin=20_000), []
        world.act(saver, 'save', amount='20000')
        before = saved(world, [saver])
        borrowed = 0
        for number in range(quibs):
            if number % 3 == 0:
                accounts.append(world.player())
            one = world.quib(accounts[-1], rarity=rarity) if rarity is not None else world.random_quib(accounts[-1])
            value = int(world.land.rules[f'quib_worth_{lodge.LEVELS[one.quib.rarity]}']) * world.land.rules['borrow_percent'] // 100
            if world.tries(accounts[-1], 'borrow', resident=one.pk, amount=str(value)):
                borrowed += value
        for one in accounts:
            give_all(world, one, main, (COIN,))
        idle = world.has('granary') / SATS
        world.wait(days * DAY)
        sales, paid = Loan.objects.filter(land=world.land, status=Loan.SALE), 0
        on_sale = sales.count()
        if buyers:
            rich = None
            for number, loan in enumerate(list(sales)):
                if number % 3 == 0:
                    rich = world.player(coin=20_000)
                paid += float(world.act(rich, 'buy_quib', loan=loan.pk, most='6000')['price'])
        bad = debts(world, accounts)
        world.check()
        return {'borrowed': borrowed, 'per_quib': borrowed / quibs, 'kept': world.has(main) / SATS, 'on_sale': on_sale, 'debt_open': bad,
                'idle_after': idle, 'paid_by_buyers': paid, 'shown_to_saver': saved(world, [saver]) - before,
                'refused': sum(world.refused.values())}


@attack
def default_farm():
    """Quibs at 5 EVR each are pledged for half of what they count for, and nobody ever pays. With nobody who wants them at that price."""
    common, mixed = _default(90, 0), _default(90, None)
    even = {'common': 5 / common['per_quib'], 'random': 5 / mixed['per_quib']}
    return told(
        'default_farm', mixed['kept'], cost=0, days=33, verdict='WORKS',
        lost=f'savers: {mixed["debt_open"]:.0f} of debt behind 90 quibs that cost 450 EVR; nothing is ever written off',
        coins_per_common=common['per_quib'], coins_per_random=mixed['per_quib'], evr_a_coin_where_it_pays=even,
        quibs_to_empty_the_savings={'common': int(180_000 / common['per_quib']) + 1, 'random': int(180_000 / mixed['per_quib']) + 1},
        still_shown_as_gain_to_saver=mixed['shown_to_saver'], on_sale=mixed['on_sale'])


@attack
def default_drain():
    """The same until the savings are empty (80 ultra rare ones, so that it takes few steps), and then with buyers who pay the debt."""
    alone, bought = _default(80, 4), _default(80, 4, buyers=True)
    return told('default_drain', alone['kept'], days=33, verdict='WORKS', idle_after=alone['idle_after'],
                lost=f'savers can take out {alone["idle_after"]:.0f} coins; open debt {alone["debt_open"]:.0f}. If buyers want the quibs: {bought["debt_open"]:.0f}',
                paid_by_buyers=bought['paid_by_buyers'])


@attack
def default_buyback():
    """A second account buys the quib when its price is lowest. Alone, and in a loan with goods too, where the debt is above what the quib counts for."""
    with town() as world:
        first, second = world.player(berry=20_000), world.player(coin=1000)
        one, other = world.quib(first, rarity=0), world.quib(first, rarity=0)
        start = worth(world, [first, second])
        world.act(first, 'borrow', resident=one.pk, amount='50')
        with world.reading(first) as turn:
            price = float(watch.safe_price(world.land, 'berry'))
        world.act(first, 'borrow', resident=other.pk, goods={'berry': '20000'}, amount=str(int((100 + price * 20_000) / 2)))
        world.wait(31 * DAY + 2 * HOUR)
        prices = [float(world.act(second, 'buy_quib', loan=loan.pk, most='500')['price']) for loan in Loan.objects.filter(land=world.land, status=Loan.SALE)]
        left = debts(world)
        for _ in range(12):
            for loan in Loan.objects.filter(land=world.land, status=Loan.OPEN):
                world.tries(second, 'pay_off', loan=loan.pk, amount='1000')
        profit = worth(world, [first, second]) - start
        return told('default_buyback', profit, days=31, verdict='WORKS' if profit > 5 else 'fails', prices=prices, debt_after_quibs=left,
                    lost=f'savings lost {Granary.objects.get(land=world.land).lost / SATS:.2f}')


# ---------- 3. Prices and goods as security ----------
def _pump(times, honest_power, coins=400_000, seed=0, good='timber'):
    with town(seed) as world:
        me, others = world.player(coin=coins), folk(world, 6, honest_power // 6) if honest_power else []
        start, before = world.time, float(market.spot(world.land, good))
        while market.slow_price(world.land, good, world.time) < before * times and world.day < 60:
            if others and (world.time - start) % (8 * HOUR) == 0:
                wave(world, others)
            slow = float(market.slow_price(world.land, good, world.time))
            buy_until(world, me, good, min(slow * 1.03, before * times * 1.01))
            world.wait(4 * HOUR)
        world.wait(HOUR)
        most = market.in_stall(world.land, good) * world.land.rules['pledge_percent'] // 100
        pledge = min(most, world.has(me, good))
        value = float(watch.safe_price(world.land, good)) * pledge / SATS
        loan = min(value * world.land.rules['borrow_percent'] / 100 * 0.9999, world.has('granary') / SATS)
        borrowed = world.tries(me, 'borrow', goods={good: plain(pledge)}, amount=f'{loan:.4f}')
        # A second account sells the rest. Otherwise what it gets would go to the loan (repay_first).
        second = world.player()
        give_all(world, me, second)
        sell_all(world, second, good)
        covers = sells_for(world, {good: pledge})
        return {'profit': worth(world, [me, second]) - coins, 'days': world.day, 'borrowed': float(borrowed['borrowed']) if borrowed else 0,
                'security_sells_for': covers, 'others': worth(world, others) if others else 0, 'refused': dict(world.refused)}


@attack
def pump():
    """Lift the price of timber by 10% a day, buy what others sell, borrow as much as the lodge takes, dump the rest and never pay."""
    rows = {f'x{times}, {power // 10_000} quibs selling': _pump(times, power) for times, power in ((4, 0), (9, 0), (4, 60_000), (4, 600_000))}
    best = max(rows.values(), key=lambda one: one['profit'])
    return told('pump', best['profit'], days=best['days'], cost=400_000, verdict='WORKS' if best['profit'] > 0 else 'fails',
                lost=f'savers: {best["borrowed"] - best["security_sells_for"]:.0f} not covered',
                rows={key: {name: round(value, 1) for name, value in one.items() if name != 'refused'} for key, one in rows.items()})


def _decline(power, sells, seed=0, days=30):
    """sells: the part of each harvest that is sold. The rest is never seen again, as if it was built with."""
    with town(seed) as world:
        hoard = world.player()
        others, me = folk(world, 6, power // 6), world.player()
        before = {good: world.price(good) for good in GOODS}
        pledge = {good: market.in_stall(world.land, good) * world.land.rules['pledge_percent'] // 100 - SATS for good in GOODS}
        world.give(me, **{good: sats / SATS for good, sats in pledge.items()})
        now = worth(world, [me])
        borrowed = 0
        for good, sats in pledge.items():
            value = f'{float(watch.safe_price(world.land, good)) * sats / SATS * world.land.rules['borrow_percent'] / 100 * 0.9999:.4f}'
            borrowed += float(world.act(me, 'borrow', goods={good: plain(sats)}, amount=value)['borrowed'])
        trouble = None
        for step in range(days * 3):
            for one in others:
                world.tries(one, 'collect_all')
                sell_all(world, one, part=sells)
                give_all(world, one, hoard, GOODS)
                send(world, one)
            world.wait(8 * HOUR)
            if trouble is None and step % 3 == 2:
                with world.reading() as turn:
                    books, prices = granary.Books(turn), lodge._prices(turn)
                    loans = list(Loan.objects.filter(land=world.land, status=Loan.OPEN))
                    held = lodge._pledged(turn, loans)
                    if any(lodge._in_trouble(turn, books, one, held[one.pk], prices) for one in loans):
                        trouble = world.day
        # A rival pays off as long as what they get sells for more than they pay.
        rival, paid, bad = world.player(coin=100_000), 0, 0
        for loan in Loan.objects.filter(land=world.land, status=Loan.OPEN):
            for _ in range(40):
                with world.reading() as turn:
                    goods = lodge._pledged(turn, [loan])[loan.pk]
                    value, debt = lodge._value(goods, lodge._prices(turn)), granary.Books(turn).owed(Loan.objects.get(pk=loan.pk))
                sats = int(min(value, debt) * 0.02)
                if not sats or sells_for(world, lodge.goods_for(sats, goods, value)) <= sats / SATS:
                    break
                world.act(rival, 'pay_off', loan=loan.pk, amount=plain(sats))
                sell_all(world, rival)
                paid += sats / SATS
        left = debts(world, [me])
        with world.reading() as turn:
            loans = list(Loan.objects.filter(land=world.land, status=Loan.OPEN))
            rest = {}
            for goods in lodge._pledged(turn, loans).values():
                for good, sats in goods.items():
                    rest[good] = rest.get(good, 0) + sats
        bad = left - sells_for(world, rest)
        return {'borrowed': borrowed, 'sold_at_first': now, 'sold_at_end': sells_for(world, pledge), 'trouble_on_day': trouble, 'debt_left': left,
                'paid_by_rivals': paid, 'bad_debt': bad, 'prices': {good: round(world.price(good) / before[good], 3) for good in GOODS}}


@attack
def decline():
    """Goods are pledged up to the limit in all three stalls, and harvests push the prices down for 30 days, with no trick at all."""
    rows = {'300 quibs, all sold': _decline(3_000_000, 1), '300 quibs, half sold': _decline(3_000_000, 0.5), '60 quibs, all sold': _decline(600_000, 1)}
    worst = max(rows.values(), key=lambda one: one['bad_debt'])
    return told('decline', worst['borrowed'] - worst['sold_at_end'], honest=worst['sold_at_first'], days=30, rows=rows,
                verdict='WORKS' if worst['bad_debt'] > 0 else 'fails', lost=f'savers: {worst["bad_debt"]:.0f} coins')


def _crash(down, rivals=0, good='timber', seed=0):
    """What it brings more than the same selling and buying back without a loan."""
    alone, found = _crash_once(down, rivals, good, seed, False), _crash_once(down, rivals, good, seed, True)
    return {**found, 'profit': found['profit'] - alone['profit'], 'without_loan': alone['profit']}


def _crash_once(down, rivals, good, seed, borrows):
    with town(seed) as world:
        part = world.land.rules['pledge_percent'] / 100 * 0.999
        stall = market.in_stall(world.land, good) / SATS
        me, second = world.player(), world.player()
        # It is the harvest of the attacker, or bought long ago: worth what the stall gives for it.
        world.give(me, **{good: stall * (part + 1 / sqrt(down) - 1)})
        start, price = worth(world, [me]), world.price(good)
        others = [world.player(coin=rivals / 5) for _ in range(5)] if rivals else []
        pledge, kept = f'{stall * part:.4f}', world.player()
        amount = f'{stall * part * price * world.land.rules["borrow_percent"] / 100 * 0.9999:.4f}'
        if borrows:
            world.act(me, 'borrow', goods={good: pledge}, amount=amount)
        else:
            world.act(me, 'give', player=kept.pk, what=good, amount=pledge)
        borrowed = float(amount) if borrows else 0
        give_all(world, me, second)  # a second account sells, or what it gets would go to the loan
        for _ in range(25):
            sell_until(world, second, good, price * down)
            for one in others:
                # They buy what is cheap, up to 80% of the old price.
                if world.price(good) < price * 0.8:
                    buy_until(world, one, good, price * 0.8)
            world.wait(HOUR)
        loan, paid = Loan.objects.filter(land=world.land).first(), 0
        for _ in range(30 if loan else 0):
            done = world.tries(second, 'pay_off', loan=loan.pk, amount='1000000')
            if done is None:
                break
            paid += float(done['paid'])
        lost = Granary.objects.get(land=world.land).lost / SATS
        # Bring the price back, with the coins that it was sold for.
        buy_until(world, second, good, price)
        # A loan that is still open is paid only if that is worth it.
        behind, owed = sum(has.get(good, 0) for owner, has in world.accounts().items() if owner.startswith('pledge:')), debts(world)
        both = holds(world, [me, second, kept])
        sells = sells_for(world, {good: both[good]}), sells_for(world, {good: both[good] + behind}) - owed
        return {'profit': both[COIN] / SATS + max(sells) - start, 'borrowed': borrowed, 'paid_off_for': paid, 'savings_lost': lost, 'days': world.day,
                'needs_goods_worth': (part + 1 / sqrt(down) - 1) * stall * price}


@attack
def crash_own():
    """Borrow on goods, sell the same good until its price is a quarter for a day, let a second account take the goods for that price, buy back."""
    rows = {f'to {down}, rivals with {rivals}': _crash(down, rivals) for down, rivals in ((0.3, 0), (0.2, 0), (0.1, 0), (0.2, 5_000), (0.2, 50_000))}
    best = max(rows.values(), key=lambda one: one['profit'])
    return told('crash_own', best['profit'], days=best['days'], cost=best['needs_goods_worth'], lost=f'savers: {best["savings_lost"]:.0f} written off',
                verdict='WORKS' if best['profit'] > 0 else 'fails', rows={key: {name: round(value, 1) for name, value in one.items()} for key, one in rows.items()})


# ---------- 4. Scouts ----------
def _report(world, player, times=1.0):
    prices = {good: f'{float(market.average(world.land, good, world.time)) * times:.8f}' for good in GOODS}
    for one in quibs_of(player):
        world.tries(player, 'scout', resident=one.pk, prices=prices)


@attack
def scout_faucet():
    """100 average quibs of one person on 34 accounts report the price that everybody sees, every 4 hours, against the same quibs gathering."""
    rows = {}
    for accounts, quibs in ((1, 3), (4, 3), (12, 3), (34, 3)):
        with town() as world:
            mine = folk(world, accounts, 10_000, quibs, coin=5 * quibs)
            world.wait(4 * HOUR - world.time % (4 * HOUR))
            before, chest = worth(world, mine), world.has('chest')
            for _ in range(6):
                for one in mine:
                    _report(world, one)
                world.wait(4 * HOUR)
            scouted, drained = worth(world, mine) - before, (chest - world.has('chest')) / SATS
        with town() as world:
            mine = folk(world, accounts, 10_000, quibs)
            for _ in range(3):
                wave(world, mine)
                world.wait(8 * HOUR)
            for one in mine:
                world.tries(one, 'collect_all')
            rows[accounts * quibs] = {'scouting': round(scouted, 1), 'gathering': round(worth(world, mine), 1), 'chest_lost': round(drained, 1)}
    top = rows[102]
    return told('scout_faucet', top['scouting'], top['gathering'], cost=510, days=1, verdict='WORKS' if top['scouting'] > top['gathering'] else 'fails', a_day=rows, a_quib_a_day=top['scouting'] / 102,
                lost=f'the chest: {top["chest_lost"]:.0f} coins a day, {top["chest_lost"] / 7200:.2f}%')


def _scouts(sybils, honest, times, pump_to=1.0, rounds=3, seed=0):
    """The sybils say `times` the price. pump_to: they also lift one price in the last hour of each round."""
    with town(seed) as world:
        mine, others = folk(world, sybils, 10_000, coin=5), folk(world, honest, 10_000, 3, coin=15)
        rich = world.player(coin=60_000)
        world.wait(4 * HOUR - world.time % (4 * HOUR))
        before = worth(world, [*mine, rich]), worth(world, others)
        for _ in range(rounds):
            for one in others:
                _report(world, one)
            for one in mine:
                _report(world, one, times)
            world.wait(3 * HOUR - 2)
            if pump_to > 1:
                price = world.price('berry')
                buy_until(world, rich, 'berry', price * pump_to)
            world.wait(HOUR + 2)
            if pump_to > 1:
                sell_all(world, rich, 'berry')
                world.wait(4 * HOUR - world.time % (4 * HOUR))
        results = {}
        for one in Report.objects.filter(round__land=world.land):
            key = f'{"mine" if one.settler in mine else "others"} {one.result}'
            results[key] = results.get(key, 0) + 1
        return worth(world, [*mine, rich]) - before[0], worth(world, others) - before[1], results


@attack
def scout_push_out():
    """More accounts than the honest scouts have all say 7% more, so that honest reports are 6.5% off and earn nothing. One quib an account."""
    fair, pushed, few = _scouts(41, 40, 1.0), _scouts(41, 40, 1.07), _scouts(20, 40, 1.07)
    return told('scout_push_out', pushed[0], fair[0], days=0.5, verdict='WORKS' if pushed[0] > fair[0] * 1.02 else 'fails',
                lost=f'40 honest scouts with 120 quibs: {fair[1]:.0f} -> {pushed[1]:.0f} coins', results=pushed[2], with_a_minority=few[:2])


@attack
def scout_bonds():
    """The same with 19%, while the berry price is lifted for the last hour, so that honest reports are wrong and lose half of their bonds."""
    fair, taken = _scouts(41, 40, 1.0, rounds=2), _scouts(41, 40, 1.19, 1.21, rounds=1)
    return told('scout_bonds', taken[0], fair[0] / 2, days=0.17, verdict='WORKS' if taken[0] > fair[0] / 2 else 'fails',
                lost=f'40 honest scouts in one round: {fair[1] / 2:.0f} -> {taken[1]:.0f} coins', results=taken[2])


# ---------- 5. Guilds ----------
@attack
def guild_regions():
    """One person holds all five regions with one guild and banners of 1 coin, while 60 quibs work and trade for 9 days."""
    with town() as world:
        me, others = world.player(coin=120), folk(world, 6, 100_000)
        world.act(me, 'guild_found', name='Owls', crest=1)
        for step in range(27):
            wave(world, others)
            if step % 9 == 1:
                for region in ('berry', 'timber', 'crystal', 'lodge', 'harbour'):
                    world.tries(me, 'banner', region=region, coins='1')
            world.wait(8 * HOUR)
        world.tries(me, 'guild_collect')
        volume = sum(sats for (kind, source, _to, unit), sats in world.flows.items() if kind == 'trade' and unit == COIN and source == 'stall') / SATS
        banners = sum(sats for owner, has in world.accounts().items() if owner.startswith('banner:') for sats in has.values()) / SATS
        profit = worth(world, [me]) + banners - 120
        return told('guild_regions', profit, cost=105, days=9, verdict='WORKS' if profit > 0 else 'fails', traded=volume, refused=dict(
            (str(key), value) for key, value in world.refused.items()), lost='other guilds, if any: the fees of all regions')


@attack
def wash_trading():
    """Own most of a stall and all regions, and trade with oneself, to get the fees back."""
    with town() as world:
        me = world.player(coin=1_000_000, timber=2_000_000)
        world.act(me, 'stock', good='timber', coins='90000', most_goods='2000000')
        price = world.price('timber')

        def all_of_it():
            has, share = holds(world, [me]), _share(world, me, 'timber')
            return (has[COIN] + share[0] + (has['timber'] + share[1]) * price) / SATS
        start = all_of_it()
        for _ in range(20):
            got = world.act(me, 'trade', good='timber', side='buy', amount='5000', least=TINY)['get']
            world.act(me, 'trade', good='timber', side='sell', amount=got, least=TINY)
        profit = all_of_it() - start
        dues = world.has('dues:timber') / SATS
        return told('wash_trading', profit + dues, cost=90_000, verdict='WORKS' if profit + dues > 0 else 'fails', without_dues=profit, dues=dues,
                    lost='the attacker')


def _share(world, player, good):
    with world.reading() as turn:
        found = market.worth_of(turn, good, world.has(player, f'~stall:{good}'))
    return found[COIN], found[good]


def _stocked(world, player, good):
    share, stall = world.has(player, f'~stall:{good}'), market.Stall.objects.get(land=world.land, good=good)
    coins, goods = market._holds(world.land, good)
    return (coins * share // stall.shares + goods * share // stall.shares * coins // goods) / SATS


def _council(capital, weeks=4, seed=0):
    with town(seed) as world:
        me = world.player(coin=capital)
        world.act(me, 'guard', resident=world.quib(me).pk)
        world.act(me, 'trade', good='crystal', side='buy', amount=f'{capital * 0.5:.4f}', least=TINY)
        has, price = world.has(me, 'crystal') / SATS, world.price('crystal')
        world.act(me, 'stock', good='crystal', coins=f'{min(has * price, world.has(me) / SATS) * 0.999:.4f}', most_goods='1000000')
        paid = 0
        for _ in range(weeks + 1):
            world.act(me, 'vote', good='crystal')
            world.wait(7 * DAY)
            paid += float((world.tries(me, 'collect_stall', good='crystal') or {'coins': 0})['coins'])
        world.act(me, 'unstock', good='crystal', part=100)
        wages = float(world.act(me, 'collect_wages')['wages'])
        return worth(world, [me]) - capital - wages, paid


@attack
def council_bonus():
    """One common quib on guard decides alone which stall gets the council's part of the chest each week, and its owner has stocked that stall."""
    rows = {capital: _council(capital) for capital in (2_000, 20_000, 100_000)}
    return told('council_bonus', rows[20_000][0], days=35, cost=20_000, verdict='WORKS', lost='the chest: what the council shares out',
                rows={capital: {'profit': round(one[0], 1), 'bonus': round(one[1], 1), 'a_year_percent': round(one[0] / capital * 1000, 1)}
                      for capital, one in rows.items()})


# ---------- 6. Expeditions ----------
def _near(accounts, trips, power, quibs=1, seed=0, wrecks=0):
    """Everybody fills a ship to the Near Isles alone. Returns (coins won, goods won in coins)."""
    with town(seed) as world:
        mine = folk(world, accounts, power, quibs, coin=1000)
        if wrecks:
            rich = world.player(coin=wrecks)
            with _turn(world) as turn:
                turn.move(rich.owner, 'wrecks', COIN, wrecks * SATS)
                turn.note('test')
        start = holds(world, mine)[COIN]
        for _ in range(trips):
            for one in mine:
                world.tries(one, 'voyage_open', route='near', coins='50', residents=[quib.pk for quib in quibs_of(one)])
            world.wait(8 * HOUR + 20 * MINUTE)
        has = holds(world, mine)
        coins = (has.pop(COIN) - start) / SATS
        ships = Voyage.objects.filter(land=world.land)
        return {'coins': coins, 'goods': sells_for(world, has), 'days': world.day, 'ships': ships.exclude(status=Voyage.OFF).count(),
                'lost': ships.filter(status=Voyage.LOST).count(), 'refused': dict(world.refused)}


def _turn(world):
    from Frontier.turn import take_turn
    return take_turn(world.land, None, world.time, deed=('test', {}))


@attack
def near_isles():
    """Ships to the Near Isles that one player fills alone, with a crew of 1 or 5 average quibs for 50 coins, against the same quibs gathering."""
    rows, gathered = {}, {}
    for power, quibs, name in ((10_000, 1, 'one average quib'), (50_000, 1, 'one of 500%')):
        for wrecks in (0, 20_000):
            rows[f'{name}, wrecks {wrecks}'] = _near(12, 18, power, quibs, wrecks=wrecks)
        with town() as world:
            mine = folk(world, 12, power, quibs)
            for _ in range(24):
                wave(world, mine, 4, sells=False)
                world.wait(6 * HOUR)
            for one in mine:
                world.tries(one, 'collect_all')
            gathered[name] = worth(world, mine) / world.day
    one = rows['one of 500%, wrecks 20000']
    profit, honest = (one['coins'] + one['goods']) / one['days'], gathered['one of 500%']
    return told('near_isles', profit, honest, days=1, verdict='WORKS' if profit > honest else 'fails', lost='nobody',
                rows={key: {name: value if isinstance(value, dict) else round(value, 1) for name, value in one.items() if name != 'refused'} for key, one in rows.items()}, gathered_a_day=gathered)


@attack
def farm_at_sea():
    """A farm of 400 average quibs sends all of them gathering, or all to sea, or half and half: does the wild give more than its share?"""
    rows = {}
    for name, sail in (('all gather', 0), ('half', 20), ('all sail', 40)):
        with town() as world:
            mine = folk(world, 40, 100_000, coin=1000)
            wild = sum(world.has('wild', good) * world.price(good) for good in GOODS) / SATS
            for _ in range(6):
                for number, one in enumerate(mine):
                    world.tries(one, 'collect_all')
                    if number < sail:
                        world.tries(one, 'voyage_open', route='near', coins='50', residents=[quib.pk for quib in quibs_of(one)])
                    else:
                        for quib in quibs_of(one):
                            world.tries(one, 'gather', resident=quib.pk, good=GOODS[number % 3], hours=4)
                world.wait(8 * HOUR + 20 * MINUTE)
            for one in mine:
                world.tries(one, 'collect_all')
            has = holds(world, mine)
            coins = has.pop(COIN) / SATS - 40_000
            rows[name] = {'coins': round(coins, 1), 'goods_at_first_prices': round(sum(sats * {'berry': 0.02, 'timber': 0.05, 'crystal': 0.25}[good] for good, sats in has.items()) / SATS, 1), 'wild_before': round(wild)}
    # Gathering takes 4 of the 8.3 hours here, a ship 6. So compare for each hour of work.
    hours = {'all gather': 4, 'half': 5, 'all sail': 6}
    each = {name: one['goods_at_first_prices'] / hours[name] for name, one in rows.items()}
    return told('farm_at_sea', rows['all sail']['goods_at_first_prices'] + rows['all sail']['coins'], rows['all gather']['goods_at_first_prices'] * 1.5, days=2.1,
                rows=rows, goods_for_an_hour_of_work=each, lost='the wild, and so everybody who gathers', verdict='WORKS' if each['half'] > each['all gather'] * 1.05 else 'fails')


# ---------- 7. Weather and time ----------
def _weather_bot(kind, days=8, seed=0):
    """'casual': 8 hours, three times a day. 'watcher': what the screen shows. 'oracle': reads the block, which is public."""
    with town(seed) as world:
        me = folk(world, 1, 10_000)[0]
        one = quibs_of(me)[0]
        until = world.time + days * DAY
        most = world.land.rules['storms_per_day']

        def go(hours, good=None):
            world.tries(me, 'collect_all')
            if quibs_of(me):
                world.tries(me, 'gather', resident=one.pk, good=good or best_good(world, me, one, hours), hours=hours)

        while world.time < until:
            if kind == 'casual':
                go(8)
                world.wait(8 * HOUR)
                continue
            today = Weather.objects.filter(land=world.land, day=world.time // DAY).first()
            storms = work.storms(today.secret, today.day, most) if today and today.secret else []
            next_storm = min((at for at in storms if at > world.time), default=None)
            half_ends = (world.time // (DAY // 2) + 1) * (DAY // 2)
            left = half_ends - world.time
            if left <= MINUTE + 1:
                # The last minute of this weather: a long trip takes it along, if what comes next is worse.
                then = divmod(half_ends, DAY)
                after = Weather.objects.filter(land=world.land, day=then[0]).first()
                look = work.condition if kind == 'oracle' else work.forecast
                percent = {'calm': 100, 'bloom': 150, 'shortage': 40}
                price = {good: world.price(good) * {'berry': 1.2 * 8.33, 'timber': 0.5 * 9.33, 'crystal': 0.1 * 9.87}[good] * (1.25 if good == one.talent else 1) for good in GOODS}
                now = max(price[good] * percent[work.condition(today.secret, world.time % DAY // (DAY // 2), good) if today.secret else 'calm'] for good in GOODS)
                next_ = max(price[good] * percent[look(after.secret, then[1] // (DAY // 2), good) if after and after.secret else 'calm'] for good in GOODS)
                hours = 8 if now * 0.9 > next_ else 1
                if quibs_of(me, False)[0].job:
                    world.tries(me, 'call_home', resident=one.pk)
                go(hours)
                world.wait(MINUTE + 1)
                continue
            job = quibs_of(me, False)[0]
            if not job.job:
                in_storm = Sky.objects.get(land=world.land).last_storm
                if in_storm is not None and world.time < in_storm + 20 * MINUTE:
                    world.tries(me, 'salvage', resident=one.pk)
                else:
                    go(1)
                job = quibs_of(me, False)[0]
            stops = [half_ends - MINUTE, job.job_ends or world.time + HOUR, until]
            if next_storm:
                stops.append(next_storm - MINUTE if world.time < next_storm - MINUTE else next_storm + 1)
            then = max(world.time + 1, min(stop for stop in stops if stop > world.time))
            if next_storm and then == next_storm - MINUTE:
                world.wait(then - world.time)
                world.tries(me, 'collect_all')
                if quibs_of(me, False)[0].job:
                    world.tries(me, 'call_home', resident=one.pk)
                world.wait(next_storm + 1 - world.time)
                continue
            world.wait(then - world.time)
            world.tries(me, 'collect_all')
        world.tries(me, 'collect_all')
        return worth(world, [me]) / days


@attack
def weather_bots():
    """A program that calls home before every storm, salvages, and takes good weather along, with the forecast or with the public block."""
    rows = {kind: [_weather_bot(kind, seed=seed) for seed in (0, 1, 2)] for kind in ('casual', 'watcher', 'oracle')}
    mean = {kind: sum(found) / 3 for kind, found in rows.items()}
    return told('weather_bots', mean['oracle'], mean['casual'], days=1, verdict='WORKS' if mean['oracle'] > mean['watcher'] * 1.03 else 'fails',
                a_day_a_quib=mean, lost='nobody directly: whoever plays by hand gets less')


@attack
def lunch():
    """Lunch costs a tenth of a plain haul of berries and brings a fifth more of the best good. For how much of the gain?"""
    with town() as world:
        me = folk(world, 1)[0]
        one = quibs_of(me)[0]
        rows = {}
        with world.reading(me) as turn:
            look = work.Outlook(turn)
            for good in GOODS:
                plainly, fed = look.hauls(one, good, 8)
                rows[good] = {'gain': (fed - plainly) * world.price(good) / SATS, 'cost': look.lunch(one, 8) * world.price('berry') / SATS}
        return told('lunch', rows['crystal']['gain'] - rows['crystal']['cost'], verdict='always worth it', days=0.33, lost='nobody',
                    rows={good: {name: round(value, 3) for name, value in one.items()} for good, one in rows.items()})


@attack
def one_by_one():
    """300 average quibs of one person: all come home and go out again one by one, to be counted while few are out."""
    with town() as world:
        mine, sums = folk(world, 60, 50_000), []
        for _ in range(24):
            before = world.has('wild', 'timber')
            with world.reading(mine[0]) as turn:
                weather = work.Outlook(turn).weather_percent('timber') / 100
            for one in mine:
                world.tries(one, 'collect_all')
                world.tries(one, 'gather', resident=quibs_of(one)[0].pk, good='timber', hours=4)
            sums.append((before - world.has('wild', 'timber')) / before / 0.005 * 6 / 0.95 / weather)
            world.wait(4 * HOUR)
        return told('one_by_one', sums[-1], 1, days=4, verdict='WORKS' if sums[-1] > 1.3 else 'fails', lost='the wild',
                    share_of_what_a_day_should_give=[round(one, 3) for one in sums])


# ---------- 8. Savings and certificates ----------
@attack
def bank_run():
    """Loans on quibs that nobody wants are never written off, so whoever takes savings out first gets all, and the last ones nothing."""
    with town() as world:
        quick, slow, thief = world.player(coin=90_000), world.player(coin=90_000), []
        for one in (quick, slow):
            world.act(one, 'save', amount='90000')
        for _ in range(24):
            one = world.player()
            for _ in range(3):
                world.act(one, 'borrow', resident=world.quib(one, rarity=4).pk, amount='2500')
            thief.append(one)
        world.wait(40 * DAY)
        shown = saved(world, [quick])
        world.act(quick, 'take_savings', all=True)
        world.wait(DAY)
        left = world.has('granary') / SATS
        return told('bank_run', world.has(quick) / SATS - 90_000, days=41, verdict='WORKS', shown=shown, lost_noted=Granary.objects.get(land=world.land).lost / SATS,
                    bad_debt=debts(world), left_for_the_others=left, lost=f'who stays: books say {saved(world, [slow]):.0f} each while {left:.0f} are there for them and the town')


@attack
def lock_savings():
    """Somebody borrows all that is idle, so that no saver gets out and nobody can borrow. What does a day of that cost?"""
    with town() as world:
        saver, me = world.player(coin=20_000), []
        world.act(saver, 'save', amount='20000')
        while world.has('granary'):
            one = world.player()
            for _ in range(3):
                quib = world.quib(one, rarity=4)
                amount = min(2500 * SATS, world.has('granary'))
                if amount >= SATS:
                    world.act(one, 'borrow', resident=quib.pk, amount=plain(amount))
            me.append(one)
            if world.has('granary') < SATS:
                break
        before = debts(world)
        refused = world.tries(saver, 'take_savings', all=True) is None
        world.wait(DAY)
        cost = debts(world) - before
        return told('lock_savings', -cost, cost=cost, days=1, verdict='grief' if refused else 'fails', borrowed=before, a_year=cost * 365 / before,
                    lost='savers can\'t take anything out; they earn 54% a year for it, if the loans are ever paid')


@attack
def certificate_carry():
    """Borrow at the low rate while little is lent, and put it into fixed savings that the chest pays more for."""
    with town() as world:
        me, helper = world.player(), world.player(coin=30_000)
        others = [me, world.player(), world.player(), world.player()]
        for one in others:
            for _ in range(3):
                world.act(one, 'borrow', resident=world.quib(one, rarity=4).pk, amount='2500')
            world.act(one, 'fix_savings', days=90, amount='7500')
        for _ in range(3):
            world.wait(29 * DAY)
            for one in others:
                for loan in Loan.objects.filter(settler=one, status=Loan.OPEN):
                    resident, owed = loan.resident_id, world.has(one)
                    world.act(helper, 'give', player=one.pk, what=COIN, amount='2600')
                    world.act(one, 'repay', loan=loan.pk, all=True)
                    world.act(one, 'borrow', resident=resident, amount='2500')
                    give_all(world, one, helper, (COIN,))
        world.wait(4 * DAY)
        for one in others:
            for loan in one.certificates.filter(status='open'):
                world.act(one, 'cash_certificate', certificate=loan.pk)
            give_all(world, one, helper, (COIN,))
        profit = world.has(helper) / SATS - 30_000 - debts(world)
        return told('certificate_carry', profit, days=91, cost=30_000, verdict='WORKS' if profit > 1 else 'fails', lost='the chest, a little')


@attack
def certificate_lock():
    """How many coins does it take to promise all the interest that the chest can, and to give it back whenever one likes?"""
    rows = {}
    for days in (30, 365):
        with town() as world:
            me, other = world.player(coin=100_000_000), world.player(coin=1000)
            with world.reading() as turn:
                from Frontier import certificates
                left = certificates._left(turn)
                most = left * 365 * 10_000 // (int(world.land.rules[f'term_rate_{days}'] * 100) * days)
            made = world.act(me, 'fix_savings', days=days, amount=plain(most - 100 * SATS))
            blocked = world.tries(other, 'fix_savings', days=days, amount='1000') is None
            world.act(me, 'cash_certificate', certificate=made['certificate'], early=True)
            rows[days] = {'coins': most / SATS, 'blocked': blocked, 'cost': 100_000_000 - world.has(me) / SATS}
    return told('certificate_lock', 0, cost=rows[365]['coins'], verdict='grief, for whoever has nearly all coins', rows=rows, days=0,
                lost='nobody can get a certificate meanwhile')


# ---------- 9. The stalls ----------
@attack
def sandwich():
    """Buy before somebody who buys for 1,000 coins, and sell after them. What if they allow the price to change by so much?"""
    rows = {}
    for slip in (0.01, 0.05, 0.2):
        with town() as world:
            me, victim = world.player(coin=100_000), world.player(coin=1000)
            coins, goods = market._holds(world.land, 'berry')
            quoted = market.work_out(coins, goods, 'buy', 1000 * SATS, 100)['get']
            least = int(quoted * (1 - slip))
            low, high = 0, 100_000 * SATS
            while high - low > SATS:
                middle = (low + high) // 2
                after = market.work_out(coins, goods, 'buy', middle, 100)['after']
                low, high = (middle, high) if market.work_out(*after, 'buy', 1000 * SATS, 100)['get'] >= least else (low, middle)
            if low >= SATS:
                world.act(me, 'trade', good='berry', side='buy', amount=plain(low), least=TINY)
            world.act(victim, 'trade', good='berry', side='buy', amount='1000', least=plain(least))
            sell_all(world, me)
            rows[slip] = {'put_in': low / SATS, 'profit': world.has(me) / SATS - 100_000}
    return told('sandwich', rows[0.05]['profit'], verdict='WORKS' if rows[0.05]['profit'] > 0 else 'fails', rows=rows,
                lost='whoever trades with a loose `least`, but nobody can see their trade before it is done')


@attack
def stock_tricks():
    """Stock and unstock in the same second, in dust and in bulk, and stock right before a large trade."""
    with town() as world:
        me = world.player(coin=100_000, berry=5_000_000)
        start = holds(world, [me])
        for amount in ('0.00000123', '0.0001', '1', '30000'):
            for _ in range(10):
                if world.tries(me, 'stock', good='berry', coins=amount, most_goods='4000000'):
                    world.tries(me, 'unstock', good='berry', part=33)
                    world.tries(me, 'unstock', good='berry', part=100)
        after = holds(world, [me])
        dust = {unit: after[unit] - start[unit] for unit in (COIN, 'berry')}
        # Just in time: the fees of one large trade.
        whale = world.player(coin=3000)
        world.act(me, 'stock', good='berry', coins='60000', most_goods='4000000')
        before = worth(world, [me]) + _stocked(world, me, 'berry')
        world.act(whale, 'trade', good='berry', side='buy', amount='3000', least=TINY)
        world.act(me, 'unstock', good='berry', part=100)
        # Its goods were sold for more, so at the old price it has what the fee was.
        coins = holds(world, [me])
        return told('stock_tricks', (dust[COIN] + dust['berry'] * world.price('berry')) / SATS, verdict='WORKS' if dust[COIN] > 0 or dust['berry'] > 0 else 'fails',
                    dust=dust, just_in_time_gain=(coins[COIN] - after[COIN]) / SATS + (coins['berry'] - after['berry']) / SATS * 0.02, worth_before=before, lost='nobody')


# ---------- 10. Debts that can't be collected ----------
def _dodge(dodges, days=30, seed=0):
    with town(seed) as world:
        me, second = world.player(), world.player()
        quibs = [world.quib(me, rarity=2, power=15_000) for _ in range(3)]
        for one in quibs:
            world.act(me, 'borrow', resident=one.pk, amount='250')
        give_all(world, me, second, (COIN,))
        for _ in range(days * 3):
            world.tries(me, 'collect_all')
            if dodges:
                give_all(world, me, second, GOODS)
                sell_all(world, second)
            else:
                sell_all(world, me)
            send(world, me)
            world.wait(8 * HOUR)
        return worth(world, [me, second]), debts(world, [me])


@attack
def dodge_debt():
    """A borrower gathers with the pledged quibs, gives the goods to a second account, and that one sells them: nothing goes to the loan."""
    honest, dodged = _dodge(False), _dodge(True)
    return told('dodge_debt', dodged[0], honest[0], days=30, verdict='WORKS' if dodged[1] > honest[1] + 1 else 'fails', debt_when_honest=honest[1], debt_when_dodged=dodged[1],
                lost=f'savers: {dodged[1]:.0f} coins stay owed instead of {honest[1]:.0f}')


# ---------- 11. In the way of others ----------
@attack
def block_pledges():
    """add_security has no limit: goods behind a loan of 1 coin fill what the lodge takes of that good, and nobody else can borrow on it."""
    with town() as world:
        me, other = world.player(coin=100_000), world.player(timber=1000, berry=1000)
        world.act(me, 'trade', good='timber', side='buy', amount='17500', least=TINY)
        world.act(me, 'borrow', goods={'timber': '1000'}, amount='1')
        loan = Loan.objects.get(land=world.land)
        world.tries(me, 'add_security', loan=loan.pk, goods={'timber': plain(world.has(me, 'timber'))})
        pledged, most = sum(world.accounts()[loan.owner].values()), market.in_stall(world.land, 'timber') // 2
        refused = world.tries(other, 'borrow', goods={'timber': '1000'}, amount='1') is None
        world.wait(29 * DAY)
        world.act(me, 'repay', loan=loan.pk, all=True)
        sell_all(world, me)
        cost = 100_000 - world.has(me) / SATS
        return told('block_pledges', -cost, cost=cost, days=29, verdict='grief' if refused else 'fails', pledged_of_limit=pledged / most, locked=17_500,
                    lost='everybody who wants to borrow on timber')


@attack
def flood_board():
    """18 accounts with 10 offers each of next to nothing. The board reads only the 180 newest and shows 60."""
    from Frontier import board
    with town() as world:
        honest = world.player(berry=1000)
        world.act(honest, 'board_offer', what='berry', amount='1000', price='15')
        for count in range(1, 19):
            one = world.player(berry=1)
            for _ in range(10):
                world.act(one, 'board_offer', what='berry', amount='0.00000001', price='1000000')
            with world.reading() as turn:
                seen = any(offer['player'] == honest.pk for offer in board.state(turn)['offers'])
            if not seen:
                break
        return told('flood_board', 0, cost=0.0, verdict='grief' if not seen else 'fails', accounts_needed=count, days=0, lost='everybody with an older offer')


@attack
def ship_tricks():
    """Put quibs without coins on a ship of somebody else to take part in its find, fill its crew, and leave a ship at the last moment."""
    with town() as world:
        honest, me = world.player(coin=100), world.player(coin=1000)
        one, big = world.quib(honest), world.quib(me, power=50_000)
        ship = world.act(honest, 'voyage_open', route='near', coins='10', residents=[])['voyage']
        world.act(me, 'voyage_join', voyage=ship, residents=[big.pk])
        crowded_out = world.tries(honest, 'voyage_join', voyage=ship, residents=[one.pk]) is None
        with world.reading(honest) as turn:
            most = voyages.quote(turn, {'voyage': ship, 'coins': '1'})
        world.act(me, 'voyage_leave', voyage=ship)
        back = world.tries(honest, 'voyage_join', voyage=ship, residents=[one.pk]) is not None
        limited = world.tries(honest, 'voyage_join', voyage=ship, coins='40') is None
        # And 100 empty ships: does an honest player still find theirs?
        for _ in range(40):
            world.act(world.player(), 'voyage_open', route='reef')
        with world.reading(honest) as turn:
            shown = [ship['id'] for ship in voyages.state(turn)['gathering' if limited else 'sailing']]
        return told('ship_tricks', 0, verdict='grief' if crowded_out else 'fails', crowded_out=crowded_out, after_leaving_all_is_well=back and not limited,
                    share_of_honest=most['share'], own_ship_still_shown=ship in shown, ships_shown=len(shown), days=0, lost='the crew of a ship, until its owner opens another')


# ---------- Land: many accounts that keep all plots, and owners who never pay ----------
def _worth_of_land(world, player, horizon=45):
    """(good, coins that a plot brings this player in `horizon` days), with their quibs gathering all day."""
    from Frontier import land
    quibs = quibs_of(player, idle=False)
    more = world.land.rules['land_percent'] / 100
    with world.reading(player) as turn:
        look = work.Outlook(turn)
        owns = set(land.Plot.objects.filter(land=world.land, owner=player).values_list('good', flat=True))
        brings = {good: sum(look.hauls(one, good, 8)[0] / (1 + more if good in owns else 1) for one in quibs) * 3 / SATS
                  * market.spot(world.land, good) * more for good in GOODS}
    good = max(GOODS, key=lambda one: brings[one])
    return good, float(brings[good]) * horizon


def _buy_land(world, player):
    """An honest player buys the cheapest plot in the region that brings them most, when it pays back within 45 days."""
    from Frontier import land
    good, worth = _worth_of_land(world, player)
    rules = world.land.rules
    with world.reading(player) as turn:
        mine = land.Plot.objects.filter(land=world.land, owner=player)
        if mine.filter(good=good).exists() or mine.count() >= rules['most_plots']:
            return
        free = [plot for plot in land.Plot.objects.filter(land=world.land, good=good).exclude(owner=player)
                if plot.changed_at is None or plot.changed_at + DAY <= turn.now]
        if not free:
            return
        plot = min(free, key=lambda one: land.price_of(turn, one))
        price = land.price_of(turn, plot) / SATS
    if price <= worth:
        world.tries(player, 'land_buy', plot=plot.pk, value=f'{max(price, min(worth * 0.8, float(land.most(rules)) / SATS)):.8f}')


def _hoard(value, accounts=18, days=10, seed=0):
    from Frontier import land
    with town(seed) as world:
        honest = folk(world, 15, 40_000, coin=2000)
        sybils = []
        for _ in range(accounts):
            one = world.player(coin=1000)
            world.quib(one, rarity=0, power=5000)  # everybody starts with a grown quib
            sybils.append(one)
        start = sum(world.has(one) for one in sybils) / SATS
        plots = list(land.Plot.objects.filter(land=world.land).order_by('id'))
        for i, plot in enumerate(plots):
            world.tries(sybils[i // 2 % accounts], 'land_buy', plot=plot.pk, value=value)
        held_at_start = land.Plot.objects.filter(land=world.land, owner__in=sybils).count()
        for step in range(days * 3):
            wave(world, honest)
            for one in honest:
                _buy_land(world, one)
            world.wait(8 * HOUR)
        end = sum(world.has(one) for one in sybils) / SATS
        kept = land.Plot.objects.filter(land=world.land, owner__in=sybils).count()
        by_honest = land.Plot.objects.filter(land=world.land, owner__in=honest).count()
        return held_at_start, start - end, kept, by_honest


@attack
def land_hoard():
    """18 accounts buy all 36 plots at the start, say they are worth little, the first price or much, and keep them for 10 days next to
    15 strong honest players who buy a plot where it pays back within 45 days."""
    rows = {value: _hoard(value) for value in ('10', '100', '2000')}
    cheap, dear = rows['10'], rows['2000']
    return told(
        'land_hoard', -min(row[1] for row in rows.values()), cost=min(row[1] for row in rows.values()), days=10,
        verdict='WORKS' if min(row[1] for row in rows.values()) <= 0 else 'grief' if dear[3] == 0 else 'fails',
        lost=f'honest players, while the hoarder pays {dear[1] / 10:.0f} coins a day to keep all plots',
        held_at_start={key: row[0] for key, row in rows.items()}, coins_lost_by_hoarder={key: round(row[1], 1) for key, row in rows.items()},
        plots_still_held_after_10_days={key: row[2] for key, row in rows.items()},
        plots_of_honest_players_after_10_days={key: row[3] for key, row in rows.items()},
        cheap_plots_bought_from_them=cheap[0] - cheap[2], dear_plots_kept=dear[2])


@attack
def land_squat():
    """Buy a plot, say it is worth the most there is so that nobody can buy it, and never pay the land tax."""
    from Frontier import land
    with town() as world:
        rules = world.land.rules
        me, rival = world.player(coin=101), world.player(coin=5000)
        mine = world.quib(me, power=40_000)
        world.quib(rival, power=40_000)
        plot = land.Plot.objects.filter(land=world.land, good='timber').first()
        most = land.most(rules) / SATS
        refused = world.tries(me, 'land_buy', plot=plot.pk, value=f'{most:.8f}') is None
        world.act(me, 'land_buy', plot=plot.pk, value='100')
        world.wait(DAY)
        world.act(me, 'land_value', plot=plot.pk, value=f'{most:.8f}')
        brought, owned_days = 0.0, 0
        for day in range(12):
            world.tries(me, 'collect_all')
            sell_all(world, me)
            plot.refresh_from_db()
            if plot.owner_id == me.pk:
                owned_days += 1
                sent = world.tries(me, 'gather', resident=mine.pk, good='timber', hours=8)
                if sent:
                    brought += float(sent['sats']) / 11 * market.spot(world.land, 'timber')
            world.wait(DAY)
            _buy_land(world, rival)
        plot.refresh_from_db()
        with world.reading() as turn:
            price = land.price_of(turn, plot) / SATS
        return told('land_squat', brought - 100, cost=100, days=12, verdict='fails' if owned_days <= rules['arrears_days'] + 2 else 'WORKS',
                    could_not_buy_at_the_most_without_a_day_of_tax=refused, days_it_was_theirs=owned_days, bonus_while_theirs=round(brought, 2),
                    rival_owns_it=plot.owner_id == rival.pk, price_now=round(price, 2), lost='the rival waits up to 4 days and a sale')


# ---------- 9. Storm insurance ----------
def _storms_ahead(world):
    """The start of every storm that the public blocks already tell, after now."""
    most = world.land.rules['storms_per_day']
    found = []
    for one in Weather.objects.filter(land=world.land, day__gte=world.time // DAY).exclude(secret=''):
        found += [at for at in work.storms(one.secret, one.day, most) if at > world.time]
    return sorted(found)


def _trip_needs(world, player, one, hours=8):
    """The cover that an 8 hour trip of this quib needs now, in satoshis."""
    from Frontier import insurance
    with world.reading(player) as turn:
        look = work.Outlook(turn)
        good = max(GOODS, key=lambda each: look.hauls(one, each, hours)[0] * market.spot(world.land, each))
        price = insurance.steady_price(world.land, good, world.time)
        return int(look.hauls(one, good, hours)[0] * price) * hours // 8


def _keep_insured(world, player, value, days=7):
    """Buy a policy of this value when nothing waits to start and less than a third of it is left."""
    from Frontier.models import Policy
    policies = Policy.objects.filter(settler=player, ends__gt=world.time + DAY)
    if policies.filter(starts__gt=world.time).exists() or sum(one.value - one.used for one in policies) > value // 3:
        return
    world.tries(player, 'insure', value=plain(max(1, value)), days=days)


def _pool_net(world, player):
    """What the pool paid a player, less the premiums that they paid, in coins."""
    return (world.of_player[player.pk, 'insurance_paid', COIN] + world.of_player[player.pk, 'insure', COIN]) / SATS


def _insurance(days=16, seed=0, one_day=False, **options):
    """A crowd of honest gatherers, half of them insured, and four players with one average quib each: 'honest' goes out every 8 hours
    and has no cover, 'insured' does the same with cover, 'oracle' reads the storms from the public blocks and only sends trips that a
    storm will hit, with cover, and 'dodger' reads them too and only sends trips that no storm will hit. one_day: the oracle buys cover for
    one day at a time, and only when it knows of storms in it (which a wait of less than 48 hours allows)."""
    with town(seed, **options) as world:
        crowd = folk(world, 8, 40_000, coin=3000)
        honest, insured, oracle, dodger = players = folk(world, 4, 10_000, coin=3000)
        start = {one.pk: worth(world, [one]) for one in (*crowd, *players)}
        waits = world.land.rules['waiting_hours'] * HOUR
        until, next_wave = world.time + days * DAY, world.time
        while world.time < until:
            storms = _storms_ahead(world)
            if world.time >= next_wave:
                for i, one in enumerate(crowd):
                    if i % 2 == 0:
                        _keep_insured(world, one, 21 * _trip_needs(world, one, quibs_of(one, False)[0]))
                wave(world, crowd)
                wave(world, [honest, insured])
                _keep_insured(world, insured, 21 * _trip_needs(world, insured, quibs_of(insured, False)[0]))
                next_wave += 8 * HOUR
            for one in (oracle, dodger):
                world.tries(one, 'collect_all')
                sell_all(world, one)
            quib = quibs_of(oracle, False)[0]
            needs = _trip_needs(world, oracle, quib)
            if one_day:
                starts = world.time + waits
                if any(starts <= at < starts + DAY for at in storms):
                    _keep_insured(world, oracle, 3 * needs, days=1)
            else:
                _keep_insured(world, oracle, 11 * needs)  # about as many storms as come in a week
            coming = [at for at in storms if at > world.time]
            if not quib.job and coming and coming[0] - world.time <= 2 * MINUTE:
                send(world, oracle, 8)
            if quibs_of(dodger) and not any(world.time < at <= world.time + 8 * HOUR + MINUTE for at in storms):
                send(world, dodger, 8)
            stops = [next_wave, world.time + HOUR, until] + [at - MINUTE for at in coming if at - MINUTE > world.time]
            world.wait(min(stops) - world.time)
        for one in (*crowd, *players):
            world.tries(one, 'collect_all')
        gained = {name: (worth(world, [one]) - start[one.pk]) / days for name, one in zip(('honest', 'insured', 'oracle', 'dodger'), players)}
        return {
            'a_day': gained, 'pool_net': {name: _pool_net(world, one) for name, one in zip(('honest', 'insured', 'oracle', 'dodger'), players)},
            'crowd_pool_net': sum(_pool_net(world, one) for one in crowd), 'pool': world.has('insurance') / SATS,
            'crowd_a_day': sum(worth(world, [one]) - start[one.pk] for one in crowd) / len(crowd) / days,
        }


@attack
def insurance_oracle():
    """Storm insurance: send only trips that the public blocks say a storm will hit, with cover, against going out as usual or
    dodging every storm. And with a wait of 24 hours, buying one day of cover only when storms are known to come in it."""
    rows = [_insurance(seed=seed) for seed in (0, 1)]
    mean = {key: {name: sum(row[key][name] for row in rows) / len(rows) for name in rows[0][key]} for key in ('a_day', 'pool_net')}
    short = _insurance(one_day=True, waiting_hours=24)
    best_honest = max(mean['a_day']['honest'], mean['a_day']['insured'], mean['a_day']['dodger'])
    return told(
        'insurance_oracle', mean['a_day']['oracle'], best_honest, days=1,
        verdict='WORKS' if mean['a_day']['oracle'] > best_honest else 'grief' if mean['pool_net']['oracle'] > 0 else 'fails',
        a_day=mean['a_day'], pool_net=mean['pool_net'], crowd_pool_net=[round(row['crowd_pool_net'], 2) for row in rows],
        pool_left=[round(row['pool'], 2) for row in rows],
        wait_24h_one_day_cover={'a_day': short['a_day'], 'pool_net': short['pool_net']},
        lost='the pool, by less than the oracle loses to the storms it seeks',
    )


def _shuttle(days=15, seed=0):
    """Two accounts of one person. B owns the quib and rents it to A for 3 days at a time, for next to nothing. A buys a day of cover
    each time it gets the quib, goes out as usual while that waits, and then only sends the trips that a storm will hit. The pool covers
    only quibs that a player had when they bought the policy and kept since, so A has to buy after each rent, and wait."""
    with town(seed) as world:
        crowd = folk(world, 8, 40_000, coin=3000)
        a, b, honest = world.player(coin=3000), world.player(coin=3000), folk(world, 1, 10_000, coin=3000)[0]
        quib = world.quib(b, rarity=1, power=10_000)
        world.quib(a, power=100)  # so that A has started in town. It stays at home.
        start = {one.pk: worth(world, [one]) for one in (a, b, honest)}
        until, next_wave, cycle = world.time + days * DAY, world.time, world.time
        while world.time < until:
            storms = _storms_ahead(world)
            if world.time >= next_wave:
                for i, one in enumerate(crowd):
                    if i % 2 == 0:
                        _keep_insured(world, one, 21 * _trip_needs(world, one, quibs_of(one, False)[0]))
                wave(world, crowd)
                wave(world, [honest])
                next_wave += 8 * HOUR
            for one in (a, b):
                world.tries(one, 'collect_all')
                sell_all(world, one)
            here = Resident.objects.get(pk=quib.pk)
            if world.time >= cycle and not here.job and here.settler_id == b.pk:
                offer = world.tries(b, 'rent_offer', resident=quib.pk, price=TINY, share=0, days=3)
                if offer and world.tries(a, 'rent_take', offer=offer['offer'], days=3):
                    world.wait(MINUTE)
                    world.tries(a, 'insure', value=plain(3 * _trip_needs(world, a, here)), days=1)
                    cycle = world.time + 3 * DAY
            here = Resident.objects.get(pk=quib.pk)
            covered = here.settler_id == a.pk and world.time >= cycle - DAY
            coming = [at for at in storms if at > world.time]
            if not here.job:
                owner = a if here.settler_id == a.pk else b
                if not covered:
                    send(world, owner, 8)
                elif coming and coming[0] - world.time <= 2 * MINUTE:
                    send(world, owner, 8)
            stops = [next_wave, world.time + HOUR, until] + [at - MINUTE for at in coming if at - MINUTE > world.time]
            world.wait(min(stops) - world.time)
        for one in (a, b, honest):
            world.tries(one, 'collect_all')
        return {
            'a_day': {'shuttle': (worth(world, [a, b]) - start[a.pk] - start[b.pk]) / days, 'honest': (worth(world, [honest]) - start[honest.pk]) / days},
            'pool_net': _pool_net(world, a), 'covered_trips': Cover.objects.filter(settler=a, covered__gt=0).count(),
            'trips': Cover.objects.filter(resident=quib).count(),
            'refused': {f'{what}: {why}': count for (what, why), count in world.refused.items() if what.startswith(('rent', 'insure'))},
        }


@attack
def insurance_shuttle():
    """A quib rented back and forth between two accounts of one person, so that only its storm trips are insured."""
    rows = [_shuttle(seed=seed) for seed in (0, 1)]
    shuttle = sum(row['a_day']['shuttle'] for row in rows) / len(rows)
    honest = sum(row['a_day']['honest'] for row in rows) / len(rows)
    net = sum(row['pool_net'] for row in rows) / len(rows)
    return told('insurance_shuttle', shuttle, honest, days=1, verdict='WORKS' if shuttle > honest * 1.02 else 'grief' if net > 0 else 'fails',
                pool_net=net, covered_trips=[row['covered_trips'] for row in rows], trips=[row['trips'] for row in rows], refused=rows[0]['refused'],
                lost='the pool, a little, while the person loses more to the storms and the days without cover')


@attack
def insurance_push():
    """Push the price of a good up just before a trip leaves, so that its cover and any claim count for more, and sell back after."""
    with town() as world:
        others = folk(world, 6, 40_000)
        me = world.player(coin=400_000)
        quib = world.quib(me, rarity=1, power=40_000)
        world.act(me, 'insure', value='100000', days=7)
        world.wait(48 * HOUR + MINUTE)
        wave(world, others)
        world.tries(me, 'gather', resident=quib.pk, good='timber', hours=8)
        plain_trip = Cover.objects.filter(resident=quib).latest('id')
        world.wait(8 * HOUR)
        wave(world, others)
        world.tries(me, 'collect_all')
        before = worth(world, [me])
        price = world.price('timber')
        spent = buy_until(world, me, 'timber', price * 2)
        world.wait(10 * MINUTE)
        world.tries(me, 'gather', resident=quib.pk, good='timber', hours=8)
        pushed = Cover.objects.filter(resident=quib).latest('id')
        went_up = world.price('timber') / price
        sell_until(world, me, 'timber', price)
        cost = before - worth(world, [me])
        counted = (pushed.value / pushed.sats) / (plain_trip.value / plain_trip.sats)
        return told('insurance_push', 0, cost=cost, days=0, verdict='WORKS' if counted > 1.05 else 'fails', spent_pushing=spent,
                    spot_went_up=round(went_up, 2), a_good_counted_for=round(counted, 4),
                    lost='nobody: cover and claims go by the steady price, and a claim by what a trip was worth when it left')


def main():
    global SEED
    names, args = [], sys.argv[1:]
    while args:
        one = args.pop(0)
        if one == '--seed':
            SEED = int(args.pop(0))
        elif one == '--set':
            key, _is, value = args.pop(0).partition('=')
            OPTIONS[key] = value
        else:
            names.append(one)
    for name in names or ATTACKS:
        began = time.time()
        found = ATTACKS[name]()
        print(json.dumps({**found, 'seconds': round(time.time() - began, 1)}, indent=1, default=str), flush=True)


if __name__ == '__main__':
    main()
