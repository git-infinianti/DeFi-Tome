import json
from fractions import Fraction
from pathlib import Path
from random import Random

from django.conf import settings
from django.db.models import Sum

from Frontier import market
from Frontier.models import BERRY, COIN, CRYSTAL, GOODS, TIMBER, Account, Event, Stall, StallShare
from Frontier.testing import SATS, SUPPLY, TownCase
from Frontier.turn import TownError, plain, read_sats, take_turn

SAMPLES = Path(settings.BASE_DIR).parent / 'games/frontier/tests/samples'
DAY = 86_400


def cases():
    """Trades of every size against stalls of every size, for the game to count the same."""
    random = Random(7)
    found = []
    for number in range(400):
        coins, goods = (random.randrange(1, 10 ** random.randrange(1, 19)) for _ in range(2))
        amount, parts, share = random.randrange(1, 10 ** random.randrange(1, 19)), random.choice((0, 1, 30, 100, 250, 1000)), random.randrange(1, 10**18)
        side = 'buy' if number % 2 else 'sell'
        told = market.work_out(coins, goods, side, amount, parts)
        found.append([str(value) for value in (
            coins, goods, side, amount, parts, told['get'], told['fee'], *told['after'],
            share, market.up(share * goods, coins) if share * goods // coins < 10**18 else -1,
        )])
    return found


class CountingTests(TownCase):
    def test_the_game_counts_the_same(self):
        path = SAMPLES / 'market_cases.json'
        self.assertEqual(json.loads(path.read_text()) if path.exists() else [], cases())

    def test_the_product_never_falls(self):
        random = Random(1)
        for _ in range(4000):
            coins, goods, amount = (random.randrange(1, 10 ** random.randrange(1, 12)) for _ in range(3))
            for side in ('buy', 'sell'):
                told = market.work_out(coins, goods, side, amount, 100)
                left = told['after']
                self.assertGreaterEqual(left[0] * left[1], coins * goods)
                self.assertGreaterEqual(min(left), 1)
                if told['get'] > 0:
                    # Nobody gains by going there and back.
                    back = market.work_out(*left, 'sell' if side == 'buy' else 'buy', told['get'], 100)
                    self.assertLessEqual(back['get'], amount)


class MarketTests(TownCase):
    def setUp(self):
        super().setUp()
        self.ann, self.bob = self.player(coin=10_000, berry=100_000), self.player(coin=10_000, berry=100_000)

    def buy(self, who, amount, good=BERRY, side='buy', least='0.00000001'):
        return self.do(who, 'trade', good=good, side=side, amount=str(amount), least=least)['result']

    def stall(self, good=BERRY):
        return Stall.objects.get(land=self.land, good=good)

    def share(self, who):
        return self.see(who)['market']['stalls'][BERRY]['mine']

    def give_bonus(self, sats, good=BERRY):
        with take_turn(self.land) as turn:
            return market.reward(turn, good, sats)

    def test_the_start(self):
        for good, price in ((BERRY, '0.02'), (TIMBER, '0.05'), (CRYSTAL, '0.25')):
            self.assertAlmostEqual(float(market.spot(self.land, good)), float(price), 9)
            self.assertAlmostEqual(float(market.average(self.land, good)), float(price), 9)
            self.assertEqual(self.has('chest', f'~stall:{good}'), self.stall(good).shares)
        self.assertAlmostEqual(sum(self.has(f'stall:{good}') for good in GOODS), SUPPLY[COIN] * SATS / 10, delta=10)
        with take_turn(self.land) as turn:
            market.begin(turn)  # once is enough
        self.assertEqual(Stall.objects.count(), 3)
        self.assertIsNone(self.see()['market']['stalls'][BERRY]['mine'])

    def test_too_little_in_the_wild_keeps_the_price(self):
        land = self.open_land(price_crystal='0.00001')
        self.assertAlmostEqual(float(market.spot(land, CRYSTAL)), 0.00001, 12)

    def test_buying_and_selling(self):
        chest, dues = self.has('chest'), self.has('dues:berry')
        said = self.do(self.ann, 'quote', good=BERRY, side='buy', amount='100')['result']
        self.assertEqual(self.has(self.ann), 10_000 * SATS)
        got = self.buy(self.ann, 100, least=said['get'])
        self.assertEqual(got, said)
        self.assertEqual((got['fee'], self.has(self.ann)), ('1', 9_900 * SATS))
        self.assertEqual(self.has(self.ann, BERRY), 100_000 * SATS + read_sats(got['get']))
        self.assertEqual((self.has('chest') - chest, self.has('dues:berry') - dues), (SATS // 10, SATS // 10))
        self.assertGreater(float(got['moves']), 0.5)
        sold = self.buy(self.ann, got['get'], side='sell')
        self.assertTrue(97 < float(sold['get']) < 99)

    def test_the_least(self):
        said = self.do(self.ann, 'quote', good=BERRY, side='buy', amount='10')['result']
        self.buy(self.bob, 1000)
        with self.assertRaisesMessage(TownError, 'The price just changed.'):
            self.buy(self.ann, 10, least=said['get'])
        self.assertEqual(self.has(self.ann), 10_000 * SATS)

    def test_refusals(self):
        wrong = [
            ('trade', {'good': good, 'side': 'buy', 'amount': 1, 'least': 1}) for good in ('coin', 'x', None, 3, [], {}, ['berry'])
        ] + [('trade', {'good': BERRY, 'side': side, 'amount': 1, 'least': 1}) for side in ('', None, [], 'BUY')] + [
            ('trade', {'good': BERRY, 'side': 'sell', 'amount': amount, 'least': '0.00000001'})
            for amount in ('0', -1, 'nan', float('inf'), [], None, '0.00000001', 10**30, 200_000)
        ] + [('trade', {'good': BERRY, 'side': 'buy', 'amount': 1}), ('quote', {'good': BERRY, 'side': 'buy'}), ('quote', {})] + [
            ('unstock', {'good': BERRY, 'part': part}) for part in (50, 0, 101, '50', None, [], 1.5, float('nan'), float('inf'), True)
        ] + [
            ('stock', {'good': BERRY, 'coins': 1, 'most_goods': 1}), ('stock', {'good': BERRY, 'coins': 1}),
            ('stock', {'good': BERRY, 'coins': 20_000, 'most_goods': 10**9}), ('collect_stall', {'good': BERRY}), ('collect_stall', {}),
        ]
        for name, data in wrong:
            with self.subTest(name=name, data=data), self.assertRaises(TownError):
                self.do(self.ann, name, **data)
        self.assertEqual((self.has(self.ann), self.has(self.ann, BERRY)), (10_000 * SATS, 100_000 * SATS))
        self.assertFalse(StallShare.objects.exists())

    def test_a_huge_trade_cannot_empty_a_stall(self):
        rich = self.player(coin=10**9, berry=10**9)
        self.buy(rich, 10**9)
        self.assertGreater(self.has('stall:berry', BERRY), 0)
        self.buy(rich, 10**9, side='sell')
        self.assertGreater(self.has('stall:berry'), 0)
        self.buy(self.ann, 1)

    def test_a_share(self):
        put = self.do(self.ann, 'stock', good=BERRY, coins='1000', most_goods='51000')['result']
        self.assertAlmostEqual(float(put['goods']), 50_000, 3)
        self.assertAlmostEqual(float(self.share(self.ann)['worth']), 2000, 5)
        self.assertEqual(self.share(self.ann)['fees'], '0')
        for _ in range(5):
            got = self.buy(self.bob, 1000)
            self.buy(self.bob, got['get'], side='sell')
        mine = self.share(self.ann)
        fees = sum(float(event.data['fee']) for event in Event.objects.filter(kind='trade')) * 0.8
        self.assertAlmostEqual(float(mine['fees']), fees * float(self.has(self.ann, '~stall:berry')) / self.stall().shares, 6)
        self.assertGreater(float(mine['worth']), float(mine['kept']))
        self.do(self.ann, 'unstock', good=BERRY, part=50)
        half = self.share(self.ann)
        self.assertAlmostEqual(float(half['fees']) * 2, float(mine['fees']), 6)
        self.assertEqual(half['coins_in'], '500')
        out = self.do(self.ann, 'unstock', good=BERRY, part=100)['result']
        self.assertGreater(float(out['coins']), 0)
        self.assertIsNone(self.share(self.ann))
        self.assertEqual(self.has(self.ann, '~stall:berry'), 0)
        with self.assertRaises(TownError):
            self.do(self.ann, 'unstock', good=BERRY, part=100)

    def test_in_and_out_gains_nothing(self):
        for coins in ('0.00000001', '0.00000777', '3.33333333', '1999'):
            before = self.has(self.ann), self.has(self.ann, BERRY)
            try:
                self.do(self.ann, 'stock', good=BERRY, coins=coins, most_goods='100000')
                self.do(self.ann, 'unstock', good=BERRY, part=100)
            except TownError:
                continue
            self.assertLessEqual(self.has(self.ann), before[0])
            self.assertLessEqual(self.has(self.ann, BERRY), before[1])

    def test_the_average(self):
        start = market.average(self.land, BERRY)
        self.wait(1800)
        got = self.buy(self.ann, 5000)
        high = market.spot(self.land, BERRY)
        self.assertGreater(high, start * Fraction(5, 4))
        self.assertEqual(market.average(self.land, BERRY), start)
        self.buy(self.ann, got['get'], side='sell')
        self.assertEqual(market.average(self.land, BERRY), start)
        self.buy(self.ann, 5000)
        high = market.spot(self.land, BERRY)
        self.wait(1800)
        self.assertAlmostEqual(float(market.average(self.land, BERRY)), float((start + high) / 2), 9)
        self.wait(1800)
        self.assertAlmostEqual(float(market.average(self.land, BERRY)), float(high), 9)

    def test_samples_stay_few(self):
        for _ in range(30):
            self.wait(600)
            self.buy(self.ann, 1)
        self.assertLessEqual(len(self.stall().samples), 7)

    def test_the_chart(self):
        self.wait(market.POINT_EVERY - 1)
        self.assertEqual(len(self.stall().history), 1)
        self.wait(1)
        self.assertEqual(len(self.stall().history), 2)
        self.buy(self.ann, 3000)
        self.wait(5 * market.POINT_EVERY + 7)
        shown = self.see()['market']['stalls'][BERRY]
        self.assertEqual(len(shown['history']), 7)
        self.assertEqual(shown['history'][2:], [shown['price']] * 5)
        self.assertGreater(float(shown['change']), 10)
        self.wait(400 * DAY)
        shown = self.see()['market']['stalls'][BERRY]
        self.assertEqual((len(shown['history']), shown['change']), (market.POINTS, '0.0'))
        self.assertGreater(self.stall().next_point, self.time)

    def test_a_bonus(self):
        chest = self.has('chest')
        self.assertEqual(self.give_bonus(700 * SATS), 700 * SATS)
        self.wait(8 * DAY)
        # Nobody but the town has a share, so all of it comes back.
        self.do(self.ann, 'stock', good=BERRY, coins='1000', most_goods='51000')
        self.assertEqual((self.has('chest'), self.has('bonus:berry')), (chest, 0))
        part = Fraction(self.has(self.ann, '~stall:berry'), self.stall().shares)
        self.give_bonus(700 * SATS)
        self.assertEqual(self.share(self.ann)['bonus'], '0')
        self.wait(DAY)
        self.assertAlmostEqual(float(self.share(self.ann)['bonus']), float(100 * part), 6)
        self.assertEqual(self.see()['market']['stalls'][BERRY]['bonus_left'], '600')
        # Who comes for one moment gets nothing.
        self.do(self.bob, 'stock', good=BERRY, coins='1999', most_goods='100000')
        self.do(self.bob, 'unstock', good=BERRY, part=100)
        self.assertIsNone(self.share(self.bob))
        self.wait(30 * DAY)
        owed = read_sats(self.share(self.ann)['bonus'])
        self.assertAlmostEqual(owed, int(700 * SATS * part), delta=5)
        before = self.has(self.ann)
        self.do(self.ann, 'unstock', good=BERRY, part=100)
        between = self.has(self.ann)
        self.assertGreater(between, before)
        self.do(self.ann, 'collect_stall', good=BERRY)
        self.assertEqual(self.has(self.ann) - between, owed)
        self.assertLess(self.has('bonus:berry'), 5)
        with self.assertRaises(TownError):
            self.do(self.ann, 'collect_stall', good=BERRY)

    def test_a_bonus_is_at_most_the_chest(self):
        self.assertEqual((self.give_bonus(0), self.give_bonus(5, 'nothing')), (0, 0))
        chest = self.has('chest')
        self.assertEqual(self.give_bonus(chest * 3), chest)
        self.assertEqual(self.has('chest'), 0)

    def test_the_same_twice(self):
        for _ in range(2):
            self.do(self.ann, 'trade', key='one', good=BERRY, side='buy', amount=10, least=1)
        self.assertEqual(self.has(self.ann), 9_990 * SATS)

    def test_anything_in_any_order(self):
        for seed in range(4):
            random = Random(seed)
            players = [self.ann, self.bob, self.player(coin=0.00001, berry=0.0005), self.player(coin=300_000, berry=9_000_000)]
            done = 0
            for _ in range(60):
                who, what = random.choice(players), random.choice(('trade', 'trade', 'stock', 'unstock', 'collect_stall', 'reward', 'wait'))
                before = self.has('stall:berry') * self.has('stall:berry', BERRY), self.stall().shares
                size = lambda unit: plain(max(1, int(self.has(who, unit) * random.choice((1e-9, 0.01, 0.4, 1)))))  # noqa: B023,E731
                try:
                    if what == 'wait':
                        self.wait(random.choice((1, 60, 4000, 3 * DAY)))
                    elif what == 'reward':
                        self.give_bonus(random.choice((1, 999, 12_345_678_901)))
                    elif what == 'trade':
                        side = random.choice(('buy', 'sell'))
                        self.buy(who, size(COIN if side == 'buy' else BERRY), side=side)
                    else:
                        self.do(who, what, good=BERRY, coins=size(COIN), most_goods=size(BERRY), part=random.choice((1, 50, 100)))
                    done += 1
                except TownError:
                    pass
                self.check(before)
            self.assertGreater(done, 25)
            # Everybody leaves, and can.
            self.wait(9 * DAY)
            for who in players:
                for name in ('unstock', 'collect_stall'):
                    try:
                        self.do(who, name, good=BERRY, part=100)
                    except TownError:
                        pass
                self.check(None)
            self.assertGreaterEqual(self.stall().shares, self.has('chest', '~stall:berry'))

    def check(self, before):
        stall = self.stall()
        product = self.has('stall:berry') * self.has('stall:berry', BERRY)
        self.assertEqual(Account.objects.filter(land=self.land, unit='~stall:berry').aggregate(all=Sum('sats'))['all'], stall.shares)
        if before is not None:
            # What one share stands for never falls: product / shares^2.
            self.assertGreaterEqual(product * before[1] ** 2, before[0] * stall.shares ** 2)
        owed = 0
        for share in stall.owners.all():
            owed += share.bonus + self.has(share.settler, '~stall:berry') * (stall.bonus_each - share.bonus_seen) // market.SCALE
        self.assertLessEqual(owed + stall.bonus_left, self.has('bonus:berry'))
