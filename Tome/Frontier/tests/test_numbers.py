"""The numbers that a new town starts with, and what keeps its economy steady. scripts/quib_economy plays months with them."""
from fractions import Fraction

from .. import market
from ..models import BERRY, GOODS
from ..testing import SATS, TownCase
from ..turn import TownError

DAY = 86_400


class SteadyTownTests(TownCase):
    USUAL = {}

    def test_the_town_buys_a_little_all_the_time(self):
        chest, wild = self.has('chest'), self.has('wild', BERRY)
        before = market.spot(self.land, BERRY)
        self.wait(1800)
        first = market.spot(self.land, BERRY)
        self.assertGreater(first, before)
        self.assertLess(first, before * Fraction(1002, 1000))  # less than any fee, so nobody can trade around it
        for _ in range(47):
            self.wait(1800)
        spent = chest - self.has('chest')
        self.assertAlmostEqual(spent / chest, 0.002, delta=0.00001)
        self.assertGreater(self.has('wild', BERRY), wild)

    def test_it_makes_no_difference_when_somebody_looks(self):
        other = self.open_land()
        for _ in range(8):
            self.wait(1800)
        self.wait(0, other)
        for good in GOODS:
            self.assertAlmostEqual(float(market.spot(self.land, good) / market.spot(other, good)), 1, delta=0.0001)

    def test_after_an_outage_it_buys_for_a_day_at_most(self):
        chest = self.has('chest')
        self.wait(30 * DAY)
        self.assertLess(chest - self.has('chest'), chest * 21 // 10_000)

    def test_a_town_from_before_buys_nothing(self):
        del self.land.options['town_buys']
        self.land.save()
        chest = self.has('chest')
        self.is_real = False
        self.wait(DAY)
        self.assertEqual(self.has('chest'), chest)


class NobodyUsesUpTheLimitTests(TownCase):
    CHOSEN = {'pledge_percent': 1}

    def test_goods_added_later_count_for_the_limit(self):
        anna, ben = self.player(berry=50_000), self.player(berry=5_000)
        loan = self.do(anna, 'borrow', amount='1', goods={BERRY: '1000'})['result']['loan']
        with self.assertRaisesMessage(TownError, 'more'):
            self.do(anna, 'add_security', loan=loan, goods={BERRY: '40000'})
        self.do(ben, 'borrow', amount='1', goods={BERRY: '1000'})


class AgreedPriceTests(TownCase):
    def report(self, percent):
        player = self.player(coin=10)
        quib = self.quib(player)
        prices = {good: f'{float(market.spot(self.land, good)) * percent / 100:.8f}' for good in GOODS}
        self.do(player, 'scout', resident=quib.pk, prices=prices)
        return player

    def test_who_agrees_on_a_wrong_price_is_not_paid(self):
        honest, liars = [self.report(100) for _ in range(2)], [self.report(107) for _ in range(4)]
        self.wait(5 * 3600)
        self.assertEqual({self.has(one) for one in (*honest, *liars)}, {10 * SATS})

    def test_who_says_what_the_market_says_is_paid(self):
        honest = [self.report(100) for _ in range(3)]
        self.wait(5 * 3600)
        self.assertTrue(all(self.has(one) > 10 * SATS for one in honest))


class SpecialtyTests(TownCase):
    """Months of play with each pair (scripts/quib_economy/months.py) kept prices within half and double of the start at 25%. At 30%
    the good that a town is short of rose to 2.2 times."""
    USUAL = {}

    def test_a_new_town_is_rich_in_one_good_and_short_of_another(self):
        rules = self.land.rules
        self.assertEqual((rules['rich_percent'], rules['poor_percent']), (25, 25))
        self.assertIn(rules['rich_good'], GOODS)
        self.assertIn(rules['poor_good'], GOODS)
        self.assertNotEqual(rules['rich_good'], rules['poor_good'])
