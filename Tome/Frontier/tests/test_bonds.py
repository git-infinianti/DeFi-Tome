from decimal import Decimal

from Frontier import bonds, deeds
from Frontier.bonds import QUIBERY, TREASURY
from Frontier.clock import DAY, WEEK
from Frontier.models import COIN, BoardOffer, RateNote, TownBond
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn


@deeds.deed('test_tax')
def _tax(turn, data):
    """Taxes as the budget of the town takes them: from a player into the treasury."""
    turn.move(turn.me, TREASURY, COIN, data['sats'])
    turn.note('tax', sats=data['sats'])


@deeds.deed('test_reserve')
def _reserve(turn, data):
    bonds.reserve_in(turn, data)


class BondCase(TownCase):
    CHOSEN = {'bond_limit_weeks': 26, 'bond_base_rate': 4, 'bond_spread': 1, 'bond_term_premium': '0.5', 'bond_risk': 4, 'quibery_band': '0.5',
              'quibery_daily': 20}

    def setUp(self):
        super().setUp()
        self.ann, self.ben = self.player('ann', coin=100_000), self.player('ben', coin=100_000)
        self.taxpayer = self.player('tax', coin=1_000_000)

    def tax(self, coins, settler=None):
        data = {'sats': int(coins * SATS)}
        with take_turn(self.land, settler or self.taxpayer, deed=('test_tax', data)) as turn:
            _tax(turn, data)

    def weeks_of_taxes(self, coins_a_week, weeks=4):
        for _week in range(weeks):
            self.wait(WEEK)
            self.tax(coins_a_week)

    def fund_quibery(self, coins):
        data = {'sats': coins * SATS, 'shipment': 0}
        with take_turn(self.land, deed=('test_reserve', data)) as turn:
            _reserve(turn, data)

    def lend(self, settler, amount, weeks=13):
        return self.do(settler, 'buy_bond', amount=str(amount), weeks=weeks)['result']


class SellingTests(BondCase):
    def test_no_taxes_no_bonds(self):
        with self.assertRaisesMessage(TownError, 'owes all that its taxes allow'):
            self.lend(self.ann, 100)

    def test_a_bond_pays_each_week_and_the_face_at_the_end(self):
        self.weeks_of_taxes(1000)
        taxes = self.has(TREASURY)
        made = self.lend(self.ann, 1000, weeks=4)
        bond = TownBond.objects.get(pk=made['bond'])
        # 4% reference, 1% spread, 0.5% * 4/52 for the term, and 4% times the share of the most that the town owes after it.
        self.assertEqual(bond.reference, 400)
        self.assertGreater(bond.rate, 500)
        self.assertLess(bond.rate, 600)
        self.assertEqual(bond.coupon, 1000 * SATS * bond.rate * 7 // (365 * 10_000))
        self.assertEqual(self.has(TREASURY), taxes + 1000 * SATS)
        before = self.has(self.ann)
        self.wait(WEEK)
        self.assertEqual(self.has(self.ann), before + bond.coupon)
        self.wait(3 * WEEK)
        self.assertEqual(self.has(self.ann), before + 4 * bond.coupon + 1000 * SATS)
        bond.refresh_from_db()
        self.assertEqual(bond.status, TownBond.PAID)

    def test_the_town_can_owe_only_so_many_weeks_of_taxes(self):
        self.weeks_of_taxes(100)
        # 26 weeks of 100 coins: 2600 with coupons.
        self.assertEqual(self.see(self.ann)['bonds']['most'], '2600')
        most = Decimal(next(one['most'] for one in self.see(self.ann)['bonds']['terms'] if one['weeks'] == 52))
        self.assertLess(most, 2600)
        with self.assertRaisesMessage(TownError, 'may borrow at most'):
            self.lend(self.ann, 2600, weeks=52)
        self.lend(self.ann, most, weeks=52)
        self.assertLessEqual(bonds.owes(self.land), 2600 * SATS)

    def test_the_more_the_town_owes_the_more_it_pays(self):
        self.weeks_of_taxes(1000)
        first = TownBond.objects.get(pk=self.lend(self.ann, 100, weeks=13)['bond'])
        TownBond.objects.get(pk=self.lend(self.ben, 15_000, weeks=13)['bond'])
        last = TownBond.objects.get(pk=self.lend(self.ann, 100, weeks=13)['bond'])
        self.assertGreater(last.rate, first.rate)

    def test_longer_pays_more(self):
        self.weeks_of_taxes(1000)
        short = TownBond.objects.get(pk=self.lend(self.ann, 100, weeks=4)['bond'])
        long = TownBond.objects.get(pk=self.lend(self.ben, 100, weeks=52)['bond'])
        self.assertGreater(long.rate, short.rate)

    def test_what_is_refused(self):
        self.weeks_of_taxes(1000)
        for data in ({'amount': '100', 'weeks': 5}, {'amount': '5', 'weeks': 4}, {'amount': '-1', 'weeks': 4}, {'amount': 'x', 'weeks': 4},
                     {'amount': '100', 'weeks': '4'}, {'amount': '10000000', 'weeks': 4}):
            with self.subTest(data), self.assertRaises(TownError):
                self.do(self.ann, 'buy_bond', **data)

    def test_the_reference_rate_comes_from_the_record(self):
        self.weeks_of_taxes(1000)
        bonds.note_rate(self.land, 650, {'kind': 'quibery', 'record': 'ab' * 32})
        bonds.note_rate(self.land, 650, {'kind': 'quibery', 'record': 'ab' * 32})  # nothing new
        self.assertEqual(RateNote.objects.filter(land=self.land).count(), 1)
        bond = TownBond.objects.get(pk=self.lend(self.ann, 100)['bond'])
        self.assertEqual(bond.reference, 650)
        shown = self.see(self.ann)['bonds']
        self.assertEqual((shown['reference'], shown['source']), ('6.5', 'quibery'))

    def test_old_towns_have_no_bonds(self):
        land = self.open_land(bond_limit_weeks=0)
        self.assertEqual(play_state(self, land), {'is_on': False})


def play_state(case, land):
    from Frontier import play
    return play.look(land)['bonds']


class LateTests(BondCase):
    def test_bonds_are_paid_first_and_late_ones_as_soon_as_taxes_come(self):
        self.weeks_of_taxes(1000)
        bond = TownBond.objects.get(pk=self.lend(self.ann, 3000, weeks=4)['bond'])
        # The budget spent everything.
        with take_turn(self.land, deed=('test_spend', {})) as turn:
            _spend(turn, {})
        before = self.has(self.ann)
        self.wait(WEEK)
        bond.refresh_from_db()
        self.assertEqual(bond.owed, bond.coupon)
        self.assertTrue(self.see(self.ann)['bonds']['is_late'])
        with self.assertRaisesMessage(TownError, 'behind with what it owes'):
            self.lend(self.ben, 100)
        self.tax(1)
        self.wait(60)
        bond.refresh_from_db()
        self.assertEqual(bond.owed, bond.coupon - SATS)
        self.assertEqual(self.has(self.ann), before + SATS)
        self.tax(1000)
        self.wait(60)
        bond.refresh_from_db()
        self.assertEqual(bond.owed, 0)
        self.assertEqual(self.has(self.ann), before + bond.coupon)

    def test_oldest_first(self):
        self.weeks_of_taxes(1000)
        first = TownBond.objects.get(pk=self.lend(self.ann, 1000, weeks=4)['bond'])
        self.wait(DAY)
        second = TownBond.objects.get(pk=self.lend(self.ben, 1000, weeks=4)['bond'])
        with take_turn(self.land, deed=('test_spend', {})) as turn:
            _spend(turn, {})
        self.wait(WEEK)
        self.tax(Decimal('0.1'))
        self.wait(60)
        first.refresh_from_db(), second.refresh_from_db()
        self.assertEqual(first.owed, first.coupon - SATS // 10)
        self.assertEqual(second.owed, second.coupon)


@deeds.deed('test_spend')
def _spend(turn, _data):
    """What the voted budget would do: spend all of the treasury on public works, which go back to the wild here."""
    turn.move(TREASURY, 'chest', COIN, turn.balance(TREASURY))
    turn.note('spent')


class QuiberyTests(BondCase):
    def setUp(self):
        super().setUp()
        self.weeks_of_taxes(1000)
        self.fund_quibery(10_000)
        self.number = self.lend(self.ann, 1000, weeks=13)['bond']

    def test_it_buys_at_the_reference_rate_and_the_band(self):
        bond = TownBond.objects.get(pk=self.number)
        shown = self.see(self.ann)['bonds']
        self.assertEqual((shown['quibery']['buys_at'], shown['quibery']['sells_at']), ('4.5', '3.5'))
        with take_turn(self.land) as turn:
            buys = bonds.price_at(turn, bond, 450)
            par = bonds.price_at(turn, bond, bond.rate)
        # It pays more than 5%, so a buyer who wants 4.5% pays more than the face. At its own rate it is worth about the face.
        self.assertGreater(buys, 1000 * SATS)
        self.assertAlmostEqual(par / SATS, 1000, delta=2)
        self.assertEqual(shown['mine'][0]['quibery_pays'], bonds.plain(buys))
        before = self.has(self.ann)
        self.assertEqual(self.do(self.ann, 'sell_bond', bond=self.number)['result']['price'], bonds.plain(buys))
        self.assertEqual(self.has(self.ann), before + buys)
        self.assertEqual(self.has(QUIBERY), 10_000 * SATS - buys)
        # The coupons go to its reserve now.
        self.wait(WEEK)
        self.assertEqual(self.has(QUIBERY), 10_000 * SATS - buys + bond.coupon)
        # And it sells for more than it paid, where buyers earn less.
        sale = self.see(self.ben)['bonds']['quibery']['for_sale'][0]
        self.do(self.ben, 'buy_quibery_bond', bond=self.number)
        self.assertEqual(TownBond.objects.get(pk=self.number).holder, self.ben)
        self.assertGreater(Decimal(sale['price']), Decimal(bonds.plain(buys)) - 1)

    def test_only_a_part_of_its_reserve_a_day(self):
        big = self.lend(self.ben, 5000, weeks=13)['bond']
        with self.assertRaisesMessage(TownError, 'bought all that it buys today'):
            self.do(self.ben, 'sell_bond', bond=big)
        self.do(self.ann, 'sell_bond', bond=self.number)

    def test_not_a_late_bond_nor_one_on_the_board(self):
        self.do(self.ann, 'board_offer', what='bond', bond=self.number, price='1100')
        with self.assertRaisesMessage(TownError, 'notice board'):
            self.do(self.ann, 'sell_bond', bond=self.number)

    def test_somebody_else_can_not_sell_it(self):
        with self.assertRaisesMessage(TownError, 'don\'t hold that bond'):
            self.do(self.ben, 'sell_bond', bond=self.number)

    def test_no_band_no_trades(self):
        land = self.open_land(bond_limit_weeks=26, quibery_band=0)
        settler = self.player('cy', land=land, coin=10)
        with self.assertRaisesMessage(TownError, 'does not trade bonds'):
            self.do(settler, 'sell_bond', bond=1)


class BoardTests(BondCase):
    def test_a_bond_changes_hands_and_the_next_coupon_goes_to_the_new_holder(self):
        self.weeks_of_taxes(1000)
        number = self.lend(self.ann, 1000, weeks=13)['bond']
        bond = TownBond.objects.get(pk=number)
        offer = self.do(self.ann, 'board_offer', what='bond', bond=number, price='1010')['result']['offer']
        shown = next(one for one in self.see(self.ben)['board']['offers'] if one['id'] == offer)
        self.assertEqual((shown['what'], shown['bond']['face']), ('bond', '1000'))
        ann = self.has(self.ann)
        self.do(self.ben, 'board_buy', offer=offer)
        self.assertEqual(self.has(self.ann), ann + 1010 * SATS)
        ben = self.has(self.ben)
        self.wait(WEEK)
        self.assertEqual(self.has(self.ben), ben + bond.coupon)
        self.assertEqual(BoardOffer.objects.get(pk=offer).status, BoardOffer.SOLD)
        self.do(self.ben, 'give', what='bond', bond=number, player=self.ann.pk)
        self.assertEqual(TownBond.objects.get(pk=number).holder, self.ann)
