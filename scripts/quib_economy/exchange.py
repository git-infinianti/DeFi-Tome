"""Months of Quib Exchange with made-up people, no network and no database of the site. Prints what pays, for honest people and for cheats.

    /home/user/venv/bin/python scripts/quib_economy/exchange.py            # everything
    /home/user/venv/bin/python scripts/quib_economy/exchange.py months tidy # some parts
    SEED=1 ... exchange.py                                                  # other dice
    EVR_PER_KB=0.01 ... exchange.py volume                                  # another network fee (0.02 is what the site takes without an estimate)

Every rule is the app's own code: orders, fills, the fee, looks, earnings days, payments, growth, jobs, lunch, votes, loans. What stands in is
the network: a ledger of who has what (Exchange.tests.network), where the EVR of a vault are separate pieces, as on the network, and every
transaction costs what Wallet.rpc._resolve_fee_satoshis asks for its size (Exchange.earnings: 150 bytes an input, 34 an EVR output, 90 a coin output).
"""
import logging
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal
from hashlib import sha256
from pathlib import Path
from random import Random
from unittest.mock import patch

TOME = Path(__file__).resolve().parents[2] / 'Tome'
PER_KB = Decimal(os.environ.get('EVR_PER_KB', '0.02'))
SEED = 1000 * int(os.environ.get('SEED', '0'))  # other dice, to see whether a finding holds


def start_django():
    """In memory, and never with the database of the site. The empty tables are kept until a migration changes."""
    import django
    from django.conf import settings
    sys.path.insert(0, str(TOME))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Tome.settings')
    os.environ.setdefault('DJANGO_DEBUG', 'True')
    settings.DATABASES['default'].update(NAME=':memory:')
    settings.DEBUG = False
    django.setup()
    from django.core.management import call_command
    from django.db import connection
    key = sha256()
    for path in sorted(TOME.glob('*/migrations/*.py')):
        key.update(path.name.encode() + path.read_bytes())
    kept = Path(tempfile.gettempdir()) / f'quib-economy-{key.hexdigest()[:16]}.sqlite3'
    connection.ensure_connection()
    if kept.exists():
        with closing(sqlite3.connect(kept)) as source:
            source.backup(connection.connection)
        return
    call_command('migrate', verbosity=0, interactive=False)
    making = kept.with_suffix(f'.{os.getpid()}')
    with closing(sqlite3.connect(making)) as target:
        connection.connection.backup(target)
    making.replace(kept)


start_django()
logging.disable(logging.CRITICAL)

from django.contrib.auth.models import User  # noqa: E402
from django.db import transaction  # noqa: E402

from Exchange import companies, earnings, fees, rules, trade, work  # noqa: E402
from Exchange.models import Company, Effort, Job, Notice, Payout, Purchase, Term, TradeFee  # noqa: E402
from Exchange.tests.network import APPLES, ExchangeCase  # noqa: E402
from Listings.models import LimitOrder, OrderExecution  # noqa: E402
from Frontier.house import lending
from Frontier.house.models import LendingMarket, Loan, PriceReport, PriceSource
from Chain.chain import EVR, Output, Party, ChainError, to_amount, to_sats  # noqa: E402
from Chain.models import ChainAction
from Quibloom import draw, rewards, options as quib_options  # noqa: E402
from Quibloom.care import EVOLVED_FORMS, baby_of  # noqa: E402
from Quibloom.models import Keeper, Quib  # noqa: E402
from Wallet import rpc  # noqa: E402

real_fee = rpc._resolve_fee_satoshis
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
TRADE_SIZE = 600  # bytes of a fill in the market: 3 inputs, 4 or 5 outputs. The buyer pays for it.
D = Decimal


class World(ExchangeCase):
    is_real = False

    def __init__(self, seed=1):
        super().__init__('look_at_nothing')
        self.random, self.numbers = Random(seed + SEED), 0
        self.vaults, self.pieces, self.spent, self.burned = set(), {}, {}, 0
        self.paid_fees = {}

    def look_at_nothing(self):
        pass

    def __enter__(self):
        self._undo = transaction.atomic()
        self._undo.__enter__()
        self.setUp()
        return self

    def __exit__(self, *_problem):
        self.doCleanups()
        transaction.set_rollback(True)
        self._undo.__exit__(None, None, None)

    def setUp(self):
        super().setUp()
        self.units[APPLES] = 8
        self.supply[APPLES] = 0
        for key in [key for key in self.ledger if key[1] == APPLES]:
            del self.ledger[key]
        dice = self.random

        class Dice:
            uniform = staticmethod(dice.uniform)
        world = self
        for target, stand_in in {
            'Quibloom.coin._resolve_fee_satoshis': real_fee,
            'Wallet.rpc._get_estimated_feerate_evr_per_kb': lambda **_options: (PER_KB, {}),
            'Wallet.rpc._get_fee_floor_evr_per_kb': lambda: (D('0.01'), {}),
            'Exchange.rules.random.SystemRandom': Dice,
            'Chain.chain.AtomicTransaction.build': lambda tx: world.build(tx),
            'Frontier.house.lending.user_party': lambda user: Party({user.username: 'key'}, user.username),
            'Frontier.house.lending.user_addresses': lambda user: [user.username] if user else [],
            'Frontier.house.lending.new_vault': lambda: self.address(f'escrow{next(self.addresses)}'),
            'Frontier.house.lending.publish_metadata': lambda *_args, **_options: 'cid',
            'Frontier.house.lending._resolve_burn_address': lambda key: 'burn',
            'Frontier.house.lending.call': self.call,
            'Chain.issuer.call': self.call, 'Frontier.house.lending.coin_units': lambda coin: self.units.get(coin, 8),
            'Frontier.house.lending.holds': lambda addresses, asset: any(self.held(address, asset) for address in addresses),
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    # ---------- The network ----------

    def fee_of(self, size):
        return real_fee(None, 1, 1, tx_size_bytes=size)

    def outputs(self, addresses, asset):
        found = []
        for address in addresses:
            if (address, asset) in self.pieces:
                found += [Output(f'{number}', 0, address, asset, sats) for number, sats in self.pieces[address, asset].items()]
            elif self.ledger.get((address, asset), 0) > 0:
                found.append(Output(address, 0, address, asset, self.ledger[address, asset]))
        return sorted(found, key=lambda one: -one.sats)

    def piece(self, address, sats):
        self.numbers += 1
        self.pieces[address, EVR][self.numbers] = sats

    def add(self, address, asset, sats):
        super().add(address, asset, sats)
        if (address, asset) in self.pieces:
            assert sats >= 0
            if sats:
                self.piece(address, sats)

    def build(self, tx):
        """As AtomicTransaction.build: the largest outputs first, until there is enough. Chain/chain.py."""
        picked, payer_evr = tx._collect()
        payer_evr += self.issue_cost(tx)
        others = sum(len(one[3]) for one in picked.values())
        size = 10 + 150 * others + sum(34 if move[2] == EVR else 90 for move in tx.moves) + 34 + 90 * len(picked) + (150 if tx.issue else 0)
        fee = self.fee_of(size + 150)
        for _attempt in range(6):
            funding = tx._pick(tx.payer, EVR, payer_evr + fee)
            needed = self.fee_of(size + 150 * len(funding))
            if needed <= fee:
                break
            fee = needed
        txid = f'{len(self.signed) + 1:064x}'
        self.signed[txid] = tx
        self.spent[txid] = funding, fee
        return {'txid': txid, 'signed': txid, 'fee': to_amount(fee)}

    def submit(self, txid):
        if txid not in self.spent:  # the garden of the tests, before this network is there
            return super().submit(txid)
        tx, (funding, fee) = self.signed[txid], self.spent[txid]
        payer = tx.payer.addresses[0]
        for sender, _to, asset, sats, *_rest in tx.moves:
            if (sender.addresses[0], asset) not in self.pieces:
                self.add(sender.addresses[0], asset, -sats)
        out = sum(sats for sender, _to, asset, sats, *_rest in tx.moves if asset == EVR and sender is tx.payer)
        if (payer, EVR) in self.pieces:
            pieces = self.pieces[payer, EVR]
            taken = sum(pieces.pop(int(one.txid)) for one in funding)
            super().add(payer, EVR, -taken)
            if taken - out - fee >= 546:
                self.add(payer, EVR, taken - out - fee)
            else:  # too little for an output, so the network gets it
                fee = taken - out
        else:
            self.add(payer, EVR, -fee - self.issue_cost(tx))
        if tx.issue:
            self.issue(tx.issue)
        for _sender, to, asset, sats, *_rest in tx.moves:
            self.add(to, asset, sats)
        self.burned += fee
        kind = 'vault' if (payer, EVR) in self.pieces else 'people'
        self.paid_fees[kind] = self.paid_fees.get(kind, 0) + fee

    def settle(self, pair, buyer, seller, quantity, price, **cut):
        cost = self.fee_of(TRADE_SIZE)
        self.add(buyer.username, EVR, -cost)
        self.burned += cost
        return super().settle(pair, buyer, seller, quantity, price, **cut)

    def call(self, method, *args):
        if method == 'getbestblockhash':
            return sha256(f'{self.moment}'.encode()).hexdigest()
        return super().call(method, *args)

    # ---------- People ----------

    def people(self, count, name='p', evr=0, coins=()):
        found = []
        for number in range(count):
            user = User.objects.create(username=f'{name}{number}')
            self.wallet_for(user)
            self.ledger[user.username, EVR] = to_sats(evr)
            if coins:
                self.hand(user, coins[number])
            found.append(user)
        return found

    def hand(self, who, amount):
        """Coins as if they had been bought or given long ago."""
        name = who if isinstance(who, str) else who.username
        self.add(name, APPLES, to_sats(round(D(amount), 8)))
        self.supply[APPLES] = D(self.supply[APPLES]) + round(D(amount), 8)

    def quib(self, user, rarity=0, form='solquib'):
        """A grown quib in a wallet. Its power is drawn as in the game."""
        self.numbers += 1
        number = self.numbers
        name = f'ROOT#QUIB-{number:08X}'
        chances = [100 if level == rarity else 0 for level in range(5)]
        for salt in range(999):
            secret = f'{number}-{salt}'.rjust(64, '0')
            _level, traits = draw.draw(secret, 'word', name, chances, 0, illustration=True)
            if traits['kind'] == baby_of(form):
                break
        quib = Quib.objects.create(
            garden=self.garden, keeper=Keeper.objects.get_or_create(garden=self.garden, user=user)[0], status=Quib.STATUS_OUT, secret=secret,
            commitment=f'{number:064x}', word='word', rarity=rarity, traits=traits, looks_key=draw.looks_key(traits), asset=name,
            vault=self.garden.pot, pet={'stage': 2, 'form': form},
        )
        self.ledger[user.username, name] = to_sats(1)
        return quib

    # ---------- Time ----------

    def start(self, **terms):
        company = self.found(**terms)
        self.pieces[company.vault.address, EVR] = {}
        return company

    def earns(self, company, evr, pieces=1):
        """As if trades with so much of a fee had just been settled."""
        for _one in range(pieces):
            self.add(company.vault.address, EVR, to_sats(D(evr) / pieces))

    def job(self, company):
        """The regular job of the site, once. Actions get into blocks."""
        company.refresh_from_db()
        earnings.refresh(company)
        self.confirm()
        company.refresh_from_db()

    def run(self, company, days, daily=None, before_end=None, growth=6):
        """Jump from look to look and from earnings day to earnings day. daily(day) and before_end(term) act in between."""
        until, day = self.moment + float(days) * DAY, 0
        tomorrow = self.moment
        while self.moment < until:
            term = company.term
            if term is None:
                return
            following = min(term.next_look_at, term.ends_at, tomorrow, until)
            if before_end and following == term.ends_at and self.moment < term.ends_at - 10 * MINUTE:
                self.moment = term.ends_at - 10 * MINUTE
                before_end(term)
            self.moment = max(self.moment, following)
            if following == tomorrow:
                tomorrow += DAY
                if daily:
                    daily(day)
                day += 1
            self.moment += timedelta(seconds=1)
            self.job(company)
            if company.growth_sats and following == term.ends_at:
                for _more in range(growth):
                    self.moment += 5 * MINUTE
                    self.job(company)

    def got(self, address, kind=None, coin=EVR):
        found = Payout.objects.filter(address=address, coin=coin).exclude(action=None)
        return to_amount(sum(found.filter(**({'kind': kind} if kind else {})).values_list('sats', flat=True)))

    def total(self, kind, coin=EVR):
        return to_amount(sum(Payout.objects.filter(kind=kind, coin=coin).exclude(action=None).values_list('sats', flat=True)))

    def swap(self, a, b, price, quantity):
        """a offers, b takes: one trade between two people."""
        self.offer(a, 'sell', price, quantity)
        return trade.trade(b, Company.objects.get(), 'buy', f'{D(quantity):f}')


def spread_out(random, count, supply):
    """A few have a lot, most have little (80 of 100 coins at a fifth of the people)."""
    parts = [random.paretovariate(1.16) for _one in range(count)]
    return [D(supply) * D(part / sum(parts)) for part in parts]


def f(value, places=2):
    return f'{float(value):,.{places}f}'


def head(text):
    print(f'\n=== {text}')


# ---------- The parts ----------

def months():
    """180 days with everybody in it: 100 holders, 40 traders, 30 with a quib, a wash trader, one who buys just for the last look."""
    head('MONTHS: 180 days, 175 people, real orders, about 85 EVR of trades a day, 100,000 coins at about 1 EVR')
    with World(3) as w:
        dice = w.random
        holders = w.people(100, 'holder', 0, spread_out(dice, 100, 70_000))
        traders = w.people(40, 'trader', 3000, [D(600)] * 40)
        workers = w.people(30, 'worker', 5, [D(30)] * 30)
        quibs = [w.quib(user, dice.choices(range(5), (55, 25, 13, 6, 1))[0], dice.choice(sorted(EVOLVED_FORMS))) for user in workers]
        whale, alt = w.people(2, 'wash', 5000, [D(2500)] * 2)
        sniper = w.people(1, 'sniper', 20000)[0]
        w.hand(w.staff, 100)
        w.ledger['staff', EVR] = to_sats(1000)
        company = w.start()
        jobs = [work.start(user, company, quib.pk, Job.WORK) for user, quib in zip(workers, quibs)]
        for user in holders[:30]:
            companies.vote(user, company, dice.choice(('0', '0', '25', '50')), None)
        world = {'price': 1.0, 'trades': 0, 'wash': D(0), 'sniper': []}
        start = {one.username: w.held(one.username, EVR) for one in (*traders, whale, alt, sniper)}
        before = sum(sats for (_address, name), sats in w.ledger.items() if name == EVR)

        def daily(day):
            world['price'] *= dice.lognormvariate(0, 0.03)
            LimitOrder.objects.filter(status__in=('pending', 'partial')).update(status='cancelled')
            for _one in range(4):
                a, b = dice.sample(traders, 2)
                price = D(world['price'] * dice.uniform(0.99, 1.01)).quantize(D('0.0001'))
                size = D(dice.uniform(5, 35)).quantize(D('0.01'))
                if w.held(a.username, APPLES) < size:
                    a, b = b, a
                w.swap(a, b, price, size)
                world['trades'] += 1
            for seller in dice.sample(traders, 2):
                if w.held(seller.username, APPLES) > 3:
                    w.offer(seller, 'sell', D(world['price'] * 1.03).quantize(D('0.0001')), D(2))
            if day % 7 == 2:
                price = D(world['price']).quantize(D('0.0001'))
                for a, b in ((whale, alt), (alt, whale)):
                    w.swap(a, b, price, D(100))
                    world['wash'] += 200 * price
            if day % 7 == 3:
                for job in Job.objects.filter(pk__in=[one.pk for one in jobs[:10]]):
                    if w.held(job.user.username, APPLES) >= 10 and not work.has_lunch(Effort.objects.filter(term=company.term, job=job).first()):
                        try:
                            work.buy_lunch(job.user, job.pk, f'{rules.lunch_price(company, company.term).normalize():f}')
                        except ChainError as exc:
                            world['refused'] = str(exc)

        w.run(company, 180, daily)
        after = sum(sats for (_address, name), sats in w.ledger.items() if name == EVR)
        assert before - after == w.burned, (before, after, w.burned)
        assert sum(w.pieces[company.vault.address, EVR].values()) == w.ledger[company.vault.address, EVR]
        volume = sum(one.price * one.quantity for one in OrderExecution.objects.exclude(buyer=None))
        earned = to_amount(sum(TradeFee.objects.values_list('sats', flat=True)))
        paid = {kind: w.total(kind) for kind in ('holder', 'worker')}
        bought = to_amount(sum(Purchase.objects.values_list('evr_sats', flat=True)))
        print(f'  {OrderExecution.objects.count()} trades for {f(volume)} EVR. Fees for the company {f(earned)}: holders got {f(paid["holder"])}, quibs {f(paid["worker"])}, '
              f'growth bought for {f(bought)}, the network took {f(to_amount(w.paid_fees.get("vault", 0)))}, left in the vault {f(w.held(company.vault.address, EVR))}')
        print(f'  EVR are all accounted for: what went missing is exactly the {f(to_amount(w.burned))} EVR of network fees.')
        held = sum(w.held(one.username, APPLES) for one in holders)
        print(f'  Holders who only held: {f(sum(w.got(one.username) for one in holders) / held / D(world["price"]) * 100 * 365 / 180, 3)}% a year in EVR. '
              f'Median holder got {f(sorted(w.got(one.username) for one in holders)[50], 4)} EVR in 180 days, '
              f'{sum(w.got(one.username) == 0 for one in holders)} of 100 got nothing yet.')
        wages = sorted(w.got(one.username, 'worker') for one in workers)
        print(f'  A quib earned {f(wages[0], 3)} to {f(wages[-1], 3)} EVR in 180 days, median {f(wages[15], 3)}.')
        cost = world['wash'] * D('0.01') + 2 * 26 * to_amount(w.fee_of(TRADE_SIZE))
        print(f'  Wash trader with {f(D(5000) / 1000)}% of the coins: {f(world["wash"])} EVR of trades with themself cost {f(cost)} EVR in fees; everything they got, also from others: {f(w.got("wash0") + w.got("wash1"))}.')
        print(f'  Lunch coins paid out: {f(w.total("holder", APPLES) + w.total("worker", APPLES))}, still in the vault: {f(w.held(company.vault.address, APPLES))}. Seasons: '
              f'{dict((name, Term.objects.filter(season=name).count()) for name in ("calm", "bull", "bear"))}')


def volume():
    """Yield by volume. 13 weeks each."""
    head(f'VOLUME: 91 days, 150 holders of coins worth 100,000 EVR, 20 common quibs, fee 1%, network {PER_KB} EVR/kB')
    print('  EVR/day  earned/yr  network/yr  holders/yr  yield%/yr  one quib/yr  days that paid  holders paid')
    for daily_volume in (0, 1, 3, 10, 100, 1000, 10000):
        with World(5) as w:
            w.people(150, 'h', 0, spread_out(w.random, 150, 100_000))
            workers = w.people(20, 'q')
            w.hand('burn', 1)
            company = w.start()
            for user in workers:
                work.start(user, company, w.quib(user).pk, Job.WORK)
            # Trades of 0.5 to 500 EVR, one fee each (fees.due). No order is needed for that.
            count = min(20, max(1, round(daily_volume / 5)))

            def daily(_day, each=D(daily_volume) / count, many=count, firm=company):
                due = fees.due(earnings.market_of(firm), each)
                for _one in range(many if due else 0):
                    w.add(firm.vault.address, EVR, due.sats)
            w.run(company, 91, daily)
            holders, quibs = w.total('holder'), w.total('worker')
            year = D(365) / 91
            days = company.company_terms.exclude(ended_at=None)
            paying = sum(int(one.result['evr'].get('holder', 0)) > 0 for one in days)
            got = sum(1 for number in range(150) if w.got(f'h{number}') > 0)
            print(f'  {daily_volume:7} {f(D(daily_volume) * 365 / 100):>10} {f(to_amount(w.paid_fees.get("vault", 0)) * year):>11} {f(holders * year):>11} {f(holders * year / 1000, 4):>10} '
                  f'{f(quibs * year / 20, 3):>12} {paying:>7} of {days.count()} {got:>10} of 150')
    for receivers in (10, 50, 150, 400, 1000, 10_000):
        batches = -(-receivers // earnings.SENT_AT_ONCE)
        cost = earnings.fee_for(200 * batches + 150 * 20 + 34 * receivers)
        coins = earnings.fee_for(200 * batches + 150 * (1 + batches) + 90 * receivers)
        print(f'  {receivers:6} receivers: the network fee set aside is {f(cost, 4)} EVR, so an earnings day pays from {f((cost + D("0.02")) / 7 * 100)} EVR/day of trades on; '
              f'less than half of it is lost from {f(2 * cost / 7 * 100)}; lunch coins only go out from {f((cost + coins * 5) / 7 * 100)}')
    for daily_volume in (10, 100, 1000, 10_000):
        print(f'  {daily_volume:6} EVR/day: with equal parts, more than {int(D(daily_volume) * 7 / 100 * D("0.6") / D("0.001")):,} holders get under 0.001 EVR a week, so they wait')


def tidy():
    """Many tiny pieces in a vault and one big one."""
    head('TIDY: the job that puts small fees together, every 5 minutes')
    for text, count, each in (('95 pieces of dust from somebody who spends 0.07 EVR', 95, D('0.00000546')), ('95 honest trades of 0.25 EVR', 95, D('0.0025')),
                              ('95 honest trades of 1 EVR', 95, D('0.01'))):
        with World(2) as w:
            w.people(3, 'h', 0, [D(100)] * 3)
            company = w.start(days='30')
            w.earns(company, 50)
            w.earns(company, each * count, count)
            before = w.held(company.vault.address, EVR)
            for _five in range(288):
                w.moment += 5 * MINUTE
                w.job(company)
            done = ChainAction.objects.filter(kind='exchange_tidy').count()
            lost = before - w.held(company.vault.address, EVR)
            print(f'  50 EVR and {text}: {done} transactions in a day, {f(lost, 3)} EVR of the shareholders gone, {len(w.pieces[company.vault.address, EVR])} pieces left')
            print(f'     cost of sending that dust: {f(to_amount(w.fee_of(10 + 150 + 34 * count)) + each * count, 4)} EVR. A year at this rate: {f(lost * 365)} EVR')


def growth_vote():
    """One coin votes, nobody else does."""
    head('GROWTH VOTE: who decides, and what happens to money that growth cannot spend')
    for voter in (False, True):
        with World(4) as w:
            w.people(50, 'h', 0, [D(2000)] * 50)
            one = w.people(1, 'tiny', 1, [D(1)])[0]
            quib = w.quib(one)
            company = w.start()
            work.start(one, company, quib.pk, Job.WORK)
            if voter:
                companies.vote(one, company, '100', None)
            w.run(company, 91, lambda _day: w.earns(company, 1))
            print(f'  1 of 100,001 coins {"votes 100% growth, nobody sells" if voter else "does not vote":32}: 91 EVR of fees -> holders {f(w.total("holder"))}, the one quib {f(w.total("worker"))}, '
                  f'in the vault {f(w.held(company.vault.address, EVR))}')


def growth_theft():
    """Three accounts of one person make up the usual price and sell to the vault."""
    head('GROWTH THEFT: three accounts of one person, no other sell orders (thin market)')
    for a_day in (100, 1000):
        _theft(a_day)
    with World(6) as w:
        w.people(5, 'h', 0, [D(2500)] * 5)
        a, b, c = w.people(3, 'cheat', 20, [D(5)] * 3)
        wall = w.people(1, 'wall', 5, [D(300)])[0]
        company = w.start()
        w.offer(wall, 'sell', D('1.02'), D(300))
        w.offer(a, 'sell', D(100), D('0.001'))
        done = trade.trade(b, company, 'buy', '0.001')
        print(f'  With somebody selling at 1.02, a trade "at 100" goes through at {f(done.average_price)}: the price can only be made up where no order is in the way.')


def _theft(a_day):
    with World(6) as w:
        holders = w.people(40, 'h', 0, [D(2500)] * 40)
        honest = w.people(2, 'honest', 500, [D(500)] * 2)
        a, b, c = cheats = w.people(3, 'cheat', 300, [D(5)] * 3)
        company = w.start()
        # The honest holders want the company to buy its coin back.
        for one in holders:
            companies.vote(one, company, '100', None)

        def daily(day):
            # Honest people trade at 1 EVR, twice a day, 40 EVR in all, and leave no orders behind.
            if day < 7:
                w.swap(honest[day % 2], honest[1 - day % 2], D(1), D(20))
                w.swap(honest[1 - day % 2], honest[day % 2], D(1), D(20))
                w.earns(company, D(a_day) / 100 - D('0.4'))
        before = sum(w.held(one.username, EVR) for one in cheats)

        def before_end(_term):
            # Trades under 1 EVR say nothing about the price (PR 120), so the ring trades whole coins at 100, three times what everybody else traded and more.
            honest = sum(D(one.price) * D(one.quantity) for one in OrderExecution.objects.all())
            number = 0
            while number * 100 < 3 * honest + 100:
                seller, buyer = ((a, b), (b, c), (c, a))[number % 3]
                w.swap(seller, buyer, D(100), D(1))
                number += 1
            world['usual'], world['trades'] = earnings.usual_price(company), number
            world['cost'] = before - sum(w.held(one.username, EVR) for one in cheats)
            w.offer(b, 'sell', D('104.99'), D('1'))
        world = {}
        w.run(company, 6.9, daily)
        before_end(None)
        w.moment = company.term.ends_at + MINUTE
        for _five in range(6):
            w.job(company)
            w.moment += 5 * MINUTE
        bought = Purchase.objects.first()
        coins = w.held(company.vault.address, APPLES)
        print(f'  Real price 1 EVR. {world["trades"]} trades of 100 EVR among the three cost {f(world["cost"], 3)} EVR and move the usual price to {f(world["usual"] or 0)}.')
        print(f'  {a_day} EVR/day of trades for a week: the vault paid {f(to_amount(bought.evr_sats) if bought else 0)} EVR for {f(coins, 4)} coins worth {f(coins)} EVR. '
              f'The cheat made {f(sum(w.held(one.username, EVR) for one in cheats) - before)} EVR in one week.')
        theirs = sum(int(company.company_terms.exclude(ended_at=None).first().held.get(one.username, 0)) for one in cheats)
        print(f'  They had {theirs * 100 / max(1, sum(int(x) for x in company.company_terms.exclude(ended_at=None).first().held.values())):.3f}% of the coins, so that is all of the growth money they may sell for (earnings.fair_shares).')


def seasons():
    head('SEASONS: one tiny trade in one company')
    with World(7) as w:
        a, b = w.people(2, 'cheat', 100, [D(10)] * 2)
        coins = [f'COIN{number}' for number in range(20)]
        for number, coin in enumerate(coins):
            w.units[coin], w.supply[coin] = 8, 1000
            w.ledger['staff', f'{coin}!'] = to_sats(1)
            w.ledger['cheat0', coin] = w.ledger['cheat1', coin] = to_sats(10)
            company = w.found(coin, f'Company {number}')
            w.offer(a, 'sell', D(1), D(1), coin)
            trade.trade(b, company, 'buy', '1')
        w.moment += 8 * DAY
        print(f'  20 companies, no price moved: {earnings.season_now("testnet", w.moment)}')
        company, before = Company.objects.get(coin='COIN0'), w.held('cheat0', EVR) + w.held('cheat1', EVR)
        w.offer(a, 'sell', D('2.01'), D('0.0001'), 'COIN0')
        trade.trade(b, company, 'buy', '0.0001')
        print(f'  One trade of 0.0002 EVR at 2.01 in one of 20 companies: {earnings.season_now("testnet", w.moment)}. It cost {f(before - w.held("cheat0", EVR) - w.held("cheat1", EVR), 4)} EVR.')
        w.moment += MINUTE
        w.offer(a, 'sell', D('0.01'), D('0.01'), 'COIN0')
        trade.trade(b, company, 'buy', '0.01')
        print(f'  The same down to 0.01: {earnings.season_now("testnet", w.moment)} with 20 companies (the average can fall by 1/20 = 5% at most).')


def looks():
    """The last look, borrowed coins, and coins made just before it."""
    head('LOOKS: the last one is at a moment that everybody knows')
    counts, regular = [], []
    for seed in range(200):
        dice, now, looked = Random(seed), 0.0, 0
        while now < 168:
            now = min(now + dice.uniform(*rules.LOOK_HOURS), 168)
            looked += 1
        counts.append(looked)
    print(f'  A term of 7 days has {min(counts)} to {max(counts)} looks, {f(sum(counts) / 200)} on average, and the last always at ends_at (rules.next_look).')
    for text, how in (('nobody cheats', None), ('has 1,000 more for the last 10 minutes only', 'last'), ('the founder makes 21 times the supply 10 minutes before', 'mint'),
                      ('founder makes the most that Evrmore allows', 'most'), ('moves the coins to a second address before and after each look', 'move')):
        with World(8) as w:
            w.people(20, 'h', 0, [D(500)] * 20)
            cheat = w.staff
            w.ledger['staff', EVR] = to_sats(1000)
            w.hand(cheat, 100)
            w.reissuable.add(APPLES)
            twin = w.people(1, 'twin')[0]
            company = w.start()
            w.earns(company, 1000)
            made = {}

            def act(_term):
                if how == 'last':
                    w.hand(cheat, 1000)
                if how in ('mint', 'most'):
                    more = D(210_000) if how == 'mint' else D(21_000_000_000) - w.supply[APPLES]
                    companies.make_more(cheat, company, f'{more:f}', APPLES)
                    made['cost'] = 100
            if how == 'move':
                def flip(_day):
                    a, b = (cheat, twin) if w.held('staff', APPLES) else (twin, cheat)
                    coins = w.held(a.username, APPLES)
                    w.add(a.username, APPLES, -to_sats(coins))
                    w.add(b.username, APPLES, to_sats(coins))
                w.run(company, D('7.01'), flip)
            else:
                w.run(company, D('7.01'), None, act)
            got = w.got('staff') + w.got('twin0')
            term = company.company_terms.exclude(ended_at=None).first()
            print(f'  Cheat with 0.99% of the coins, {text}: {f(got)} of {f(w.total("holder"))} EVR ({f(got / w.total("holder") * 100)}%), {term.looks} looks')
    print('  Borrowing for the last look (the lending of the Counting House, 2 to 81% a year): 1,000 coins for 10 minutes at 81% cost '
          f'{f(D(1000) * 81 / 100 * 10 / (365 * 24 * 60), 5)} coins, and count as if they had been owned for 1 look of about 19.')
    for daily_volume in (100, 1000, 10_000):
        part = D(daily_volume) * 7 / 100 * D('0.6') / D('19.6') / 100_000
        print(f'  {daily_volume:6} EVR/day, coins worth 100,000 EVR: the last look is worth {f(part * 1_000, 4)} EVR per 1,000 EVR of coins; buying and selling again costs at least {f(1000 * D("0.02"))} EVR with 1% twice')


def wash():
    head('WASH: fees that come back to somebody who trades with themself (rules.workers_percent, rules.share_out)')
    print('  part of the coins | no quib | half of the quibs | all quibs   (percent of the fee that comes back, without network fees)')
    for part in (10, 25, 50, 75, 90, 100):
        row = []
        for quibs in (0, 50, 100):
            pot = 100_000_000
            for_work = pot * 40 // 100
            back = rules.share_out(for_work, {'me': quibs, 'them': 100 - quibs}).get('me', 0) + rules.share_out(pot - for_work, {'me': part, 'them': 100 - part}).get('me', 0)
            row.append(f'{back / pot * 100:6.1f}%')
        print(f'  {part:8}%          {"   ".join(row)}')
    with World(9) as w:
        me, alt = w.people(2, 'me', 3000, [D(4500)] * 2)
        w.people(10, 'h', 0, [D(100)] * 10)
        company = w.start()
        work.start(me, company, w.quib(me).pk, Job.WORK)
        before = w.held('me0', EVR) + w.held('me1', EVR)
        w.run(company, 28, lambda day: w.swap(*((me, alt) if day % 2 else (alt, me)), D(1), D(500)))
        after = w.held('me0', EVR) + w.held('me1', EVR)
        print(f'  Played out: 90% of the coins and the only quib, 500 EVR a day with themself for 28 days: fees {f(D(28 * 5))}, net {f(after - before)} EVR.')


def workers():
    head('QUIBS: power, bonuses, many cheap ones')
    values = quib_options.defaults()
    average = [float(rewards.average(values, rarity)) for rarity in range(5)]
    print(f'  Average power by rarity: {", ".join(f"{one:.0f}%" for one in average)}. One ultra rare works like {average[4] / average[0]:.1f} commons.')
    company, term, job = Company(trade='berry', terms={'lunch': '10', 'workers': '40'}), Term(wanted='berry'), Job(kind='work', power=10_000, talent='berry')
    job.quib_id = company.chief_id = 1
    plain = 10_000 * 3600
    print(f'  Talent x demand x lead x lunch: {rules.points(job, company, term, 3600, True) / plain:.2f} times a quib with none of them.')
    for mine, others in ((1, 5), (5, 5), (20, 20), (100, 20)):
        print(f'  {mine:3} common quibs beside {others} others of the same kind: {mine / (mine + others) * 100:.0f}% of the pot; each brings {f(D(28) / (mine + others) * 365 / 7, 2)} EVR/yr at 1,000 EVR/day')
    print('  Lunch at 10 coins of 1 EVR, 20 equal quibs, one eats (part 1/20 -> 1.5/20.5), and gets back 40% x 1.5/20.5 of the coins:')
    for daily_volume in (100, 1000, 10_000):
        pot = D(daily_volume) * 7 / 100 * D('0.4')
        gain = pot * (D('1.5') / D('20.5') - D(1) / 20)
        print(f'    {daily_volume:6} EVR/day: +{f(gain, 3)} EVR of wages for {f(10 - 10 * D("0.4") * D("1.5") / D("20.5"))} EVR of coins. It pays when lunch costs less than {f(gain / (1 - D("0.4") * D("1.5") / D("20.5")), 3)} EVR')
    with World(10) as w:
        one = w.people(1, 'one', 1, [D(1)])[0]
        a = w.start()
        w.units['PEARS'], w.supply['PEARS'] = 8, 1000
        w.ledger['staff', 'PEARS!'] = to_sats(1)
        b = w.found('PEARS', 'Pear Lab')
        quib = w.quib(one)
        work.start(one, a, quib.pk, Job.WORK)
        w.moment += 2 * HOUR
        work.start(one, b, quib.pk, Job.WORK)
        w.moment += 2 * HOUR
        for firm in (a, b):
            work.count_all(firm)
        seconds = [effort.points // Job.objects.first().power for effort in Effort.objects.order_by('id')]
        print(f'  One quib at two companies in 4 hours: counted {seconds} seconds, open jobs {Job.objects.filter(ended_at=None).count()}. It is never counted twice.')
        # Away and back between two looks.
        w.ledger['one0', quib.asset] = 0
        w.moment += 2 * HOUR
        w.ledger['one0', quib.asset] = to_sats(1)
        work.count_all(b)
        print(f'  Out of the wallet for 2 hours between two looks: counted {Effort.objects.get(job__company=b).points // Job.objects.first().power - seconds[1]} seconds all the same (a look is never sooner than 3 hours after the last).')


def takeover():
    head('TAKEOVER: 51% for one term, terms that stay after the coins are sold')
    for of_boss in (1, 9):
        _majority(of_boss)
    _flip_and_warnings()


def _majority(of_boss):
    with World(11) as w:
        w.people(49, 'small', 0, [D(1000)] * 49)
        boss = w.people(1, 'boss', 100)[0]
        w.hand(boss, 51_000)
        rest = [*[boss] * (of_boss - 1), *w.people(10 - of_boss, 'worker')]
        company = w.start()
        for user in (boss, *rest):
            work.start(user, company, w.quib(user).pk, Job.WORK)
        share = []

        def note(_day):
            w.earns(company, 10)
        w.run(company, D('7.01'), note)
        took = company.manager == boss
        companies.vote(boss, company, '0', Job.objects.filter(user=boss).first().quib_id)
        companies.change(boss, company, '', {'fee': '2', 'workers': '80', 'lunch': '1000000', 'days': '7'})
        w.run(company, 21, note)
        for term in company.company_terms.exclude(ended_at=None).order_by('number'):
            mine = to_amount(sum(Payout.objects.filter(term=term, address='boss0').values_list('sats', flat=True)))
            whole = to_amount(sum(Payout.objects.filter(term=term).values_list('sats', flat=True)))
            minority = to_amount(sum(Payout.objects.filter(term=term, kind='holder').exclude(address='boss0').values_list('sats', flat=True)))
            share.append(f'{f(mine / whole * 100, 1)}/{f(minority / whole * 100, 1)}')
        print(f'  51% on average after one term: runs it = {took}. Terms 80% for quibs, own quib leads, {of_boss} of 10 equal quibs. Part of the majority/of the other holders, term by term: {", ".join(share)} %')


def _flip_and_warnings():
    with World(12) as w:
        w.people(50, 'small', 0, [D(1000)] * 50)
        boss = w.people(1, 'boss', 100)[0]
        w.hand(boss, 50_100)
        company = w.start()
        w.run(company, D('7.01'), lambda _day: w.earns(company, 10))
        companies.change(boss, company, '', {'fee': '0', 'workers': '80', 'lunch': '1000000', 'days': '30'})
        w.add('boss0', APPLES, -to_sats(50_100))
        w.add('small0', APPLES, to_sats(20_000))
        w.add('small1', APPLES, to_sats(30_100))
        w.run(company, D('7.01'), lambda _day: w.earns(company, 10))
        term, founder = company.term, company.manager == w.staff
        companies.change(w.staff, company, '', {'fee': '1', 'workers': '40', 'lunch': '10', 'days': '7'})
        print(f'  Sold everything right after: a term later the founder runs it again = {founder}, but the terms are fee {company.terms["fee"]}%, workers {company.terms["workers"]}%, and the next earnings day is {(term.ends_at - w.moment).days + 1} days away. '
              'New terms only start after that.')
    # When does somebody hear about it?
    for days in (3, 7, 30):
        with World(13) as w:
            w.people(10, 'small', 0, [D(1000)] * 10)
            a, b = w.people(2, 'pair', 0, [D(7900)] * 2)
            company = w.start(days=str(days))
            state = {}

            def daily(_day):
                spent = 1 - (company.term.ends_at - w.moment) / timedelta(days=days)
                # 30.6% on each of two accounts, put together after a third of the term. Much later is not enough.
                if 'at' not in state and spent >= 0.33:
                    state['at'] = w.moment
                    w.add('pair1', APPLES, -to_sats(7900))
                    w.add('pair0', APPLES, to_sats(7900))

            end = company.term.ends_at
            w.run(company, D(days) + D('0.01'), daily)
            first = Notice.objects.filter(user=w.staff, company=company).exclude(key__startswith='control').order_by('created_at').first()
            print(f'  Term of {days} days, 61% on two accounts, put together late: takes over = {company.manager == a}, first warning {f((end - first.created_at).total_seconds() / 3600, 1) if first and first.created_at <= end else 0} hours before')
    with World(14) as w:
        w.people(5, 'small', 0, [D(1000)] * 5)
        boss = w.people(1, 'boss', 100, [D(20000)])[0]
        company = w.start()
        w.run(company, D('7.01'), None)
        companies.close_down(w.staff, company)
        w.run(company, D('7.01'), None)
        again = w.found()
        print(f'  The founder can throw out a majority: close (status {company.status}), found again, runs it = {again.manager == w.staff}, for a first term of up to 30 days.')


def shared():
    head('SHARED COIN: most of the coins lie in games')
    with World(15) as w:
        w.people(10, 'h', 0, [D(480)] * 10)
        w.address('casino')
        w.hand('casino', 95_000)
        boss = w.people(1, 'boss', 10)[0]
        w.hand(boss, 4_900)
        company = w.start()
        w.run(company, D('7.01'), lambda _day: w.earns(company, 10))
        print(f'  95.3% in a casino or town. {f(D(4900) / D("1047"), 2)}% of all coins runs the company = {company.manager == boss}, and got {f(w.got("boss0"))} of 70 EVR. The 95,000 in the games got {f(w.got("casino"))}.')


def lent():
    """Loans of the coin (bets) and against the coin."""
    head('LOANS: a coin whose price is known can be locked up, and its founder can make more of it')
    with World(16) as w:
        saver, victim = w.people(2, 'saver', 60_000)
        site = w.address('lendpot')
        action = ChainAction.objects.create(user=w.staff, kind='x', summary='', txid='a' * 64, signed_tx='', status='confirmed', network_mode='testnet')
        w.units['LEND'], w.supply['LEND'] = 8, 50_000
        market = LendingMarket.objects.create(coin=EVR, receipt_asset='LEND', vault=site, opened_by=w.staff, open_action=action, network_mode='testnet')
        w.ledger['lendpot', EVR] = to_sats(50_000)
        w.ledger['saver0', 'LEND'] = to_sats(50_000)
        founder = w.people(1, 'founder', 200)[0]
        w.hand('saver1', 10_000)
        w.ledger['founder0', f'{APPLES}!'] = to_sats(1)
        w.ledger['staff', f'{APPLES}!'] = 0
        w.reissuable.add(APPLES)
        source = PriceSource.objects.create(name='s', reporter=w.staff, channel_asset='X~S', open_action=action, network_mode='testnet')
        PriceReport.objects.create(source=source, coin=APPLES, price_evr=D(1), metadata_cid='c', expires_at=w.moment + DAY, action=ChainAction.objects.create(
            user=w.staff, kind='x', summary='', txid='b' * 64, signed_tx='', status='confirmed', network_mode='testnet'))
        company = companies.found(founder, APPLES, 'Apple Orchard', '', Company.FARM, {'fee': '1', 'workers': '40', 'lunch': '10', 'days': '7'})
        before = w.held('founder0', EVR)
        companies.make_more(founder, company, '100000', APPLES)
        w.confirm()
        lending.borrow(founder, market, '50000', APPLES, '100000')
        w.confirm()
        print(f'  Reported price 1 EVR, honest. The founder makes 100,000 coins for {f(before - w.held("founder0", EVR) + 50_000)} EVR (with the loan ticket), locks them up and borrows all {f(w.held("founder0", EVR) - before)} EVR (net) of a pot of 50,000. '
              f'Left in the pot: {f(w.held("lendpot", EVR))}.')
        w.units['LENDA'], w.supply['LENDA'] = 8, 10_000
        w.address('applepot')
        w.ledger['applepot', APPLES] = to_sats(10_000)
        apples = LendingMarket.objects.create(coin=APPLES, receipt_asset='LENDA', vault=_vault('applepot'),
                                              opened_by=w.staff, open_action=action, network_mode='testnet')
        w.ledger['saver0', 'LENDA'] = to_sats(10_000)
        shorter = victim
        bet = trade.start_bet(shorter, company, '1000', '1700', D(90))
        w.confirm()
        loan = bet.loan
        print('  A bet: 1,000 coins borrowed at 1 EVR with 1,700 EVR locked (at most 60%). When the reported price is')
        for price in ('1.2', '1.3', '1.6', '2', '5'):
            PriceReport.objects.filter(coin=APPLES).update(price_evr=D(price))
            state = lending.loan_states([Loan.objects.get(pk=loan.pk)])[0]
            try:
                sale = lending.quote_liquidation(loan)
                worth = f'whoever pays it off gets {f(sale.receive)} EVR for {f(sale.debt_value)} EVR of coins ({f(sale.receive - sale.debt_value)})'
            except ChainError as exc:
                worth = str(exc)
            print(f'    {price:>4}: health {f(state.health)}, {worth}')
        # How long is a price believed?
        w.moment += timedelta(hours=23)
        PriceReport.objects.filter(coin=APPLES).update(price_evr=D(1))
        print(f'  A report counts for 24 hours. 23 hours later the site still says {f(lending.current_price(APPLES))}, whatever the market did (trades do not move it: the bet can only be squeezed on the way out).')
        w.moment += 2 * HOUR
        try:
            lending.quote_liquidation(loan)
        except ChainError as exc:
            print(f'  Without a new report nobody can pay off an unsafe loan: "{exc}"')


def _vault(address):
    from Wallet.models import WalletAddress
    return WalletAddress.objects.get(address=address)


def borrowed_control():
    head('BORROWED COINS: they vote, get dividends and take companies over')
    with World(17) as w:
        w.people(30, 'h', 0, [D(1000)] * 30)
        taker = w.people(1, 'taker', 60_000, [D(1)])[0]
        lender = w.people(1, 'lender', 1)[0]
        action = ChainAction.objects.create(user=w.staff, kind='x', summary='', txid='a' * 64, signed_tx='', status='confirmed', network_mode='testnet')
        site = w.address('applepot')
        w.units['LENDA'], w.supply['LENDA'] = 8, 40_000
        w.hand('applepot', 40_000)
        w.ledger['lender0', 'LENDA'] = to_sats(40_000)
        market = LendingMarket.objects.create(coin=APPLES, receipt_asset='LENDA', vault=site, opened_by=w.staff, open_action=action, network_mode='testnet')
        source = PriceSource.objects.create(name='s', reporter=w.staff, channel_asset='X~S', open_action=action, network_mode='testnet')
        PriceReport.objects.create(source=source, coin=APPLES, price_evr=D(1), metadata_cid='c', expires_at=w.moment + 90 * DAY, action=ChainAction.objects.create(
            user=w.staff, kind='x', summary='', txid='b' * 64, signed_tx='', status='confirmed', network_mode='testnet'))
        company = w.start()
        w.earns(company, 700)
        w.moment += HOUR
        lending.borrow(taker, market, '32000', EVR, '54000')
        w.confirm()
        loan = Loan.objects.get()
        w.run(company, D('7.01'))
        due = lending.interest_due(loan, 8, w.moment)
        print(f'  40,000 of 70,001 coins lie in the lending pot. 32,000 borrowed for a week at {loan.rate}% a year cost {f(due)} coins, with 54,000 EVR locked (they come back). '
              f'Runs the company = {company.manager == taker}. Dividends: {f(w.got("taker0"))} of {f(w.total("holder"))} EVR. The lenders got {f(w.got("lender0"))}.')


PARTS = {one.__name__: one for one in (months, volume, tidy, growth_vote, growth_theft, seasons, looks, wash, workers, takeover, shared, lent, borrowed_control)}


def main():
    chosen = sys.argv[1:] or list(PARTS)
    for name in chosen:
        began = time.time()
        PARTS[name]()
        print(f'  ({time.time() - began:.0f} s)')


if __name__ == '__main__':
    main()
