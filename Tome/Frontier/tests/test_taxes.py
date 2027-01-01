"""Taxes, the town budget that players vote on, and public works (taxes.py)."""
import json
from fractions import Fraction
from pathlib import Path
from random import Random

from django.test import SimpleTestCase

from Frontier import deeds, market, taxes, work
from Frontier.clock import DAY, HOUR
from Frontier.models import COIN, Budget, Event, TaxPaid, Works
from Frontier.testing import SATS, TownCase
from Frontier.tests.test_work import WorkCase
from Frontier.turn import TownError, plain, read_sats, take_turn

WEEK = 7 * DAY


@deeds.deed('test_fund')
def _fund(turn, data):
    """Coins from the chest into a fund of the budget, as if taxes had paid for them."""
    turn.move('chest', data['to'], COIN, data['sats'])
    turn.note('test_fund')


class TaxCase(TownCase):
    CHOSEN = {'taxes': True}

    def fund(self, line, coins):
        data = {'to': taxes.fund(line), 'sats': coins * SATS}
        with take_turn(self.land, deed=('test_fund', data)) as turn:
            _fund(turn, data)

    def taxes(self, settler=None):
        return self.see(settler)['taxes']

    def budget(self):
        return Budget.objects.get(land=self.land, is_over=False)

    def paid(self, settler):
        return sum(TaxPaid.objects.filter(settler=settler).values_list('sats', flat=True))

    def pay_tax(self, settler, coins):
        """Pay about so much sales tax, by buying berries."""
        self.do(settler, 'trade', good='berry', side='buy', amount=str(coins * 200), least='0.00000001')


SAMPLES = Path(__file__).resolve().parents[3] / 'games' / 'frontier' / 'tests' / 'samples'


def taxed_cases():
    """Trades with a sales tax, as the game has to count them too."""
    random, found = Random(7), []
    for _ in range(200):
        coins, goods, amount = (random.randrange(1, 10 ** random.randrange(2, 13)) for _ in range(3))
        side, fee, tax = random.choice(('buy', 'sell')), random.choice((0, 100, 250)), random.choice((0, 1, 50, 200, 1000))
        told = market.with_tax(coins, goods, side, amount, fee, tax)
        found.append([str(value) for value in (coins, goods)] + [side] + [str(value) for value in (amount, fee, tax, told['get'], told['tax'], told['fee'])])
    return found


class CountingTests(SimpleTestCase):
    def test_the_game_has_the_same_cases(self):
        """python -c "..." can write them again: json.dumps(taxed_cases()) into tests/samples/taxed_cases.json."""
        path = SAMPLES / 'taxed_cases.json'
        self.assertEqual(json.loads(path.read_text()) if path.exists() else [], taxed_cases())


class SalesTaxTests(TaxCase):
    def test_a_buyer_pays_it_out_of_what_they_give(self):
        ann = self.player(coin=1000)
        coins, goods = market._holds(self.land, 'berry')
        quote = self.do(ann, 'quote', good='berry', side='buy', amount='100')['result']
        self.assertEqual(quote['tax'], '0.5')
        expected = market.work_out(coins, goods, 'buy', 100 * SATS - SATS // 2, 100)
        self.assertEqual(read_sats(quote['get']), expected['get'])
        self.do(ann, 'trade', good='berry', side='buy', amount='100', least='0.00000001')
        self.assertEqual((self.has(ann), self.has(ann, 'berry')), (900 * SATS, expected['get']))
        self.assertEqual((self.has('treasury'), self.paid(ann)), (SATS // 2, SATS // 2))
        self.assertEqual(self.taxes(ann)['treasury'], '0.5')

    def test_a_seller_pays_it_out_of_what_they_get(self):
        ann = self.player(berry=1000)
        coins, goods = market._holds(self.land, 'berry')
        plain_sale = market.work_out(coins, goods, 'sell', 1000 * SATS, 100)
        tax = -(-plain_sale['get'] * 50 // 10_000)
        got = self.do(ann, 'trade', good='berry', side='sell', amount='1000', least='0.00000001')['result']
        self.assertEqual((read_sats(got['get']), read_sats(got['tax'])), (plain_sale['get'] - tax, tax))
        self.assertEqual((self.has(ann), self.has('treasury')), (plain_sale['get'] - tax, tax))
        self.assertEqual(market._holds(self.land, 'berry')[0], coins - plain_sale['get'] - plain_sale['leaves'])

    def test_a_town_from_before_has_none(self):
        self.land = self.open_land(taxes=False)
        ann = self.player(coin=1000, land=self.land)
        self.assertEqual(self.do(ann, 'quote', good='berry', side='buy', amount='100')['result']['tax'], '0')
        self.do(ann, 'trade', good='berry', side='buy', amount='100', least='0.00000001')
        self.assertEqual((self.has('treasury'), TaxPaid.objects.count(), Budget.objects.filter(land=self.land).count()), (0, 0, 0))
        self.assertIsNone(self.taxes(ann))
        self.assertFalse(Event.objects.filter(land=self.land, kind='income_tax').exists())


class IncomeTaxTests(TaxCase):
    def test_wages_pay_income_tax_before_loans(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'guard', resident=quib.pk)
        self.wait(DAY)
        got = read_sats(self.do(ann, 'collect_wages')['result']['wages'])
        tax = got * 500 // 10_000
        self.assertEqual((self.has(ann), self.has('treasury'), self.paid(ann)), (got - tax, tax, tax))
        self.assertTrue(Event.objects.filter(kind='income_tax', settler=ann, data__tax=plain(tax)).exists())

    def test_selling_goods_is_not_income(self):
        ann = self.player(berry=100)
        self.do(ann, 'trade', good='berry', side='sell', amount='100', least='0.00000001')
        self.assertFalse(Event.objects.filter(kind='income_tax').exists())


class BudgetTests(TaxCase):
    def test_without_enough_voters_the_first_split_counts(self):
        ann = self.player(coin=1000)
        self.pay_tax(ann, 2)
        self.do(ann, 'budget_vote', sales_tax='2', income_tax='20', split={'reserve': 100})
        treasury, chest = self.has('treasury'), self.has('chest')
        self.wait(WEEK)
        old = Budget.objects.get(land=self.land, number=1)
        self.assertEqual((old.is_over, old.voters), (True, 1))
        new = self.budget()
        self.assertEqual((new.number, new.sales_tax, new.income_tax, new.split), (2, 50, 500, taxes.FIRST_SPLIT))
        for line in ('buyback', 'repairs', 'guards', 'relief'):
            self.assertEqual(read_sats(old.spent[line]), treasury * taxes.FIRST_SPLIT[line] // 10_000, line)
        self.assertEqual(self.has('treasury'), 0)
        self.assertGreaterEqual(self.has('chest') - chest, treasury * 2000 // 10_000)

    def test_votes_weigh_the_taxes_that_were_paid(self):
        ann, bob, cay = self.player(coin=10_000), self.player(coin=10_000), self.player(coin=10_000)
        for settler, coins in ((ann, 10), (bob, 3), (cay, 2)):
            self.pay_tax(settler, coins)
        self.do(ann, 'budget_vote', sales_tax='1', income_tax='10', split={'roads': 50, 'reserve': 50})
        self.do(bob, 'budget_vote', sales_tax='0', income_tax='0', split={'reserve': 100})
        self.do(cay, 'budget_vote', sales_tax='2', income_tax='20', split={'guards': 100})
        mine = self.taxes(ann)['mine']
        self.assertEqual(mine['vote']['split']['roads'], 50)
        weights = {settler: self.paid(settler) for settler in (ann, bob, cay)}
        self.wait(WEEK)
        new = self.budget()
        # Ann paid more than the other two together: her rates are the middle.
        self.assertEqual((new.sales_tax, new.income_tax), (100, 1000))
        total = sum(weights.values())
        self.assertEqual(new.split['roads'], 5000 * weights[ann] // total)
        self.assertEqual(new.split['guards'], 10_000 * weights[cay] // total)
        self.assertEqual(sum(new.split.values()), 10_000)

    def test_what_a_vote_refuses(self):
        ann = self.player()
        self.quib(ann)
        for data, problem in (
            ({'sales_tax': '3', 'income_tax': '5', 'split': {'reserve': 100}}, 'at most 2%'),
            ({'sales_tax': '1', 'income_tax': '25', 'split': {'reserve': 100}}, 'at most 20%'),
            ({'sales_tax': '0.001', 'income_tax': '5', 'split': {'reserve': 100}}, 'two decimal places'),
            ({'sales_tax': '1', 'income_tax': '5', 'split': {'reserve': 90}}, 'add up to 100%'),
            ({'sales_tax': '1', 'income_tax': '5', 'split': {'castle': 100}}, 'Share out'),
            ({'sales_tax': '1', 'income_tax': '5', 'split': {'reserve': 99.5, 'roads': 0.5}}, 'whole percentage'),
        ):
            with self.subTest(problem):
                with self.assertRaisesMessage(TownError, problem):
                    self.do(ann, 'budget_vote', **data)

    def test_rounds_catch_up_however_late(self):
        self.player()
        self.wait(3 * WEEK + HOUR)
        self.assertEqual(self.budget().number, 4)

    def test_guards_and_stores_are_paid_over_the_round(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'guard', resident=quib.pk)
        self.fund('guards', 700)
        self.wait(DAY)
        # Spent evenly over what is left of the round, in whole hours.
        self.assertAlmostEqual(self.has(ann) / (100 * SATS), 1, delta=0.04)
        self.assertEqual(self.has(ann) + self.has(taxes.fund('guards')), 700 * SATS)

    def test_public_stores_buy_only_below_the_average_of_the_day(self):
        ann = self.player(berry=200_000)
        self.fund('buyback', 700)
        self.wait(3 * HOUR)
        # Prices stood still, so nothing was bought.
        self.assertEqual(self.has(taxes.fund('buyback')), 700 * SATS)
        self.do(ann, 'trade', good='berry', side='sell', amount='200000', least='0.00000001')
        wild = self.has('wild', 'berry')
        self.wait(3 * HOUR)
        spent = 700 * SATS - self.has(taxes.fund('buyback'))
        self.assertGreater(spent, 0)
        self.assertLess(spent, 30 * SATS)
        self.assertGreater(self.has('wild', 'berry'), wild)


class WorksTests(TaxCase):
    def test_a_fund_builds_and_keeps_a_work(self):
        self.fund('roads', 320)
        self.wait(WEEK)
        roads = Works.objects.get(land=self.land, what='roads')
        # 100 and then 200 for the second level.
        self.assertEqual((roads.level, self.has(taxes.fund('roads'))), (2, 20 * SATS))
        self.assertEqual(self.taxes()['works']['roads'], {'level': 2, 'most': 5, 'percent': 6, 'next': '400', 'upkeep': '15'})
        self.wait(WEEK)
        # The upkeep of 15 is paid.
        self.assertEqual((Works.objects.get(pk=roads.pk).level, self.has(taxes.fund('roads'))), (2, 5 * SATS))
        self.wait(WEEK)
        # Not any more.
        self.assertEqual((Works.objects.get(pk=roads.pk).level, self.has(taxes.fund('roads'))), (1, 0))

    def test_roads_bring_more_and_a_sea_wall_keeps_storms_off(self):
        ann = self.player()
        quib = self.quib(ann)
        before = read_sats(self.see(ann)['work']['idle'][quib.pk]['trips']['timber'][8]['haul'])
        Works.objects.filter(land=self.land, what='roads').update(level=2)
        after = read_sats(self.see(ann)['work']['idle'][quib.pk]['trips']['timber'][8]['haul'])
        self.assertAlmostEqual(after / before, 1.06, 3)
        plain_damage = work.damage(self.land, ann, Fraction(0))
        Works.objects.filter(land=self.land, what='seawall').update(level=3)
        self.assertEqual(work.damage(self.land, ann, Fraction(0)), plain_damage * Fraction(76, 100))
        # Changed behind the back of the game.
        self.is_real = False


class GrantTests(TaxCase, WorkCase):
    def test_the_repair_fund_pays_back_half(self):
        ann = self.player(coin=50_000, berry=100_000, timber=100_000, crystal=50_000)
        self.do(ann, 'build', what='cart')
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='timber', hours=8)
        self.wait(8 * HOUR)
        self.do(ann, 'collect', resident=quib.pk)
        self.fund('repairs', 1000)
        coins = self.has(ann)
        got = self.do(ann, 'repair', what='cart')['result']
        price = {good: read_sats(sats) for good, sats in got['price'].items()}
        value = sum(int(market.spot(self.land, good) * sats) for good, sats in price.items())
        self.assertEqual(read_sats(got['grant']), value // 2)
        self.assertEqual(self.has(ann) - coins, value // 2)

    def test_storm_relief_shares_what_there_is(self):
        ann, bob = self.player(), self.player()
        a, b = self.quib(ann), self.quib(bob, power=30_000)
        for settler, quib in ((ann, a), (bob, b)):
            self.do(settler, 'gather', resident=quib.pk, good='timber', hours=8)
        self.fund('relief', 1)
        self.storm(HOUR)
        self.wait(HOUR)
        [event] = Event.objects.filter(kind='storm_relief')
        paid = {int(key): read_sats(value) for key, value in event.data['paid'].items()}
        self.assertLess(int(event.data['part']), 100)
        self.assertAlmostEqual(paid[bob.pk] / paid[ann.pk], 3, 1)
        self.assertLessEqual(sum(paid.values()), SATS)
        self.assertEqual(self.has(taxes.fund('relief')), SATS - sum(paid.values()))
