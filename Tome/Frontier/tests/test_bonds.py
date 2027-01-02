from decimal import Decimal
from unittest.mock import patch

from Chain.chain import EVR, ChainError, to_amount, to_sats
from Frontier import bond_wharf, bonds, deeds, granary, wharf
from Frontier.bonds import QUIBERY, TREASURY
from Frontier.clock import DAY, WEEK
from Frontier.models import COIN, EVR as EVR_UNIT, BoardOffer, Deed, TownBond
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn
from Media.asset_metadata import read_asset_metadata

from .network import NetworkCase
from .test_open import MIXED


@deeds.deed('test_tax')
def _tax(turn, data):
    """Taxes as the budget of the town takes them: from a player into the treasury."""
    turn.move(turn.me, TREASURY, COIN, data['sats'])
    turn.note('tax', sats=data['sats'])


@deeds.deed('test_reserve')
def _reserve(turn, data):
    bonds.reserve_in(turn, data)


class BondCase(TownCase):
    CHOSEN = {'taxes': True, 'bond_limit_weeks': 26, 'bond_base_rate': 4, 'bond_spread': 1, 'bond_term_premium': '0.5', 'bond_risk': 4, 'quibery_band': '0.5',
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
        # Taxes go on. When a round of the budget ends, the treasury keeps the next coupons and a growing part of the face.
        for _week in range(3):
            self.tax(1000)
            self.wait(WEEK)
        self.assertEqual(self.has(self.ann), before + 4 * bond.coupon + 1000 * SATS)
        bond.refresh_from_db()
        self.assertEqual(bond.status, TownBond.PAID)

    def test_the_budget_shares_out_only_what_bonds_do_not_need(self):
        self.weeks_of_taxes(1000)
        self.lend(self.ann, 2000, weeks=4)
        self.wait(WEEK)
        # A round ended: the next coupon and half of the face (two of four weeks by the next round) stayed.
        with take_turn(self.land) as turn:
            kept = bonds.keep_back(turn, self.time + WEEK)
        self.assertEqual(self.has(TREASURY), kept)
        self.assertGreater(kept, 1000 * SATS)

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

    def test_the_reference_rate_follows_the_quibery_where_the_town_does(self):
        self.weeks_of_taxes(1000)
        # The central bank's rate is recorded in a deed; bonds must read that rate on replay, too.
        data = {'percent': '6.5'}
        with take_turn(self.land, deed=('quibery_rate', data)) as turn:
            granary.follow(turn, data)
        bond = TownBond.objects.get(pk=self.lend(self.ann, 100)['bond'])
        shown = self.see(self.ann)['bonds']
        self.assertEqual(bond.reference, 650)
        self.assertEqual((shown['reference'], shown['source']), ('6.5', 'quibery'))
        old = self.open_land(follows_reference=False)
        self.assertEqual(play_state(self, old)['source'], 'town_rules')
        self.assertEqual(play_state(self, old)['reference'], '4')

    def test_old_towns_have_no_bonds(self):
        land = self.open_land(taxes=False)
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

    def test_lending_and_selling_at_once_gains_nothing(self):
        bond = TownBond.objects.get(pk=self.number)
        with take_turn(self.land) as turn:
            # It pays more than 5%, so somebody who wants 4.5% would pay more than the face. The Quibery pays what it is worth at its own rate.
            self.assertGreater(bonds.price_at(turn, bond, 450), 1000 * SATS)
            par = bonds.price_at(turn, bond, bond.rate)
        self.assertLessEqual(par, 1000 * SATS)
        self.assertGreater(par, 999 * SATS)
        before = self.has(self.ann) + 1000 * SATS
        self.do(self.ann, 'sell_bond', bond=self.number)
        self.assertLessEqual(self.has(self.ann), before)

    def test_it_buys_at_the_reference_rate_and_the_band(self):
        bond = TownBond.objects.get(pk=self.number)
        data = {'percent': '8'}
        with take_turn(self.land, deed=('quibery_rate', data)) as turn:
            granary.follow(turn, data)
        shown = self.see(self.ann)['bonds']
        self.assertEqual((shown['quibery']['buys_at'], shown['quibery']['sells_at']), ('8.5', '7.5'))
        with take_turn(self.land) as turn:
            buys = bonds.price_at(turn, bond, 850)
        # The rate went up after it was sold, so it is worth less than its face now.
        self.assertLess(buys, 1000 * SATS)
        self.assertEqual(shown['mine'][0]['quibery_pays'], bonds.plain(buys))
        self.assertEqual(self.do(self.ann, 'sell_bond', bond=self.number)['result']['price'], bonds.plain(buys))

    def test_its_reserve_and_the_coupons(self):
        bond = TownBond.objects.get(pk=self.number)
        with take_turn(self.land) as turn:
            buys = bonds.price_at(turn, bond, bonds._buys_at(turn, bond))
        before = self.has(self.ann)
        self.assertEqual(self.do(self.ann, 'sell_bond', bond=self.number)['result']['price'], bonds.plain(buys))
        self.assertEqual(self.has(self.ann), before + buys)
        self.assertEqual(self.has(QUIBERY), 10_000 * SATS - buys)
        # The coupons go to its reserve now.
        self.wait(WEEK)
        self.assertEqual(self.has(QUIBERY), 10_000 * SATS - buys + bond.coupon)
        # And it sells for more than it pays, where buyers earn less. So buying and selling back loses.
        sale = Decimal(self.see(self.ben)['bonds']['quibery']['for_sale'][0]['price'])
        self.do(self.ben, 'buy_quibery_bond', bond=self.number)
        self.assertEqual(TownBond.objects.get(pk=self.number).holder, self.ben)
        self.wait(DAY)
        back = Decimal(self.do(self.ben, 'sell_bond', bond=self.number)['result']['price'])
        self.assertLess(back, sale)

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
        land = self.open_land(quibery_band=0)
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


class BondWharfTests(NetworkCase):
    """A bond to a wallet as a unique asset with its terms, and back into town by whoever holds it then."""

    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED, bond_limit_weeks=26, taxes=True)
        self.stored = []

        def keep(document):
            self.stored.append(document)
            return self.store(document)
        patcher = patch('Frontier.bond_wharf.store_asset_metadata', keep)
        patcher.start()
        self.addCleanup(patcher.stop)
        for user in (self.anna, self.ben):
            self.ledger[user.username, EVR] = to_sats(100)
            wharf.bring(self.land, user, EVR_UNIT, '10')
        self.confirm()
        self.anna_settler = self.land.settlers.get(user=self.anna)

    def bond(self):
        data = {'face': 1000 * SATS, 'weeks': 4}
        with take_turn(self.land, self.anna_settler, deed=('test_bond', data)) as turn:
            return _bond(turn, data)

    def test_out_and_in_by_somebody_else_with_what_fell_due(self):
        bond = self.bond()
        evr = self.held('anna', EVR)
        bond_wharf.take_out(self.land, self.anna, bond.pk)
        bond.refresh_from_db()
        self.assertEqual((bond.status, self.held('anna', bond.asset)), (TownBond.LEAVING, 1))
        self.assertRegex(bond.asset, r'#BOND-[0-9A-F]{8}$')
        self.assertGreaterEqual(evr - self.held('anna', EVR), 5)
        document = self.stored[-1]
        self.assertEqual(read_asset_metadata(document, bond.asset).problems, ())
        terms = document['quib_frontier']
        self.assertEqual((terms['face'], terms['weeks'], terms['rate_bp'], terms['coupon']), ('1000', 4, bond.rate, bonds.plain(bond.coupon)))
        # The record up to that deed has the bond, and the deed after it moved the bond out.
        self.assertEqual(Deed.objects.get(land=self.land, number=terms['record']['deed']).digest, terms['record']['digest'])
        self.assertIn('"what":"bond_moves"', Deed.objects.get(land=self.land, number=terms['record']['deed'] + 1).body)
        self.assertIn('quib_frontier', document['evrmore_asset']['proof'])
        self.confirm()
        bond.refresh_from_db()
        self.assertEqual((bond.status, bond.holder), (TownBond.OUT, None))
        # A coupon falls due while it is in a wallet, and waits for it.
        data = {'sats': 100 * SATS}
        with take_turn(self.land, deed=('test_tax_from', data)) as turn:
            _tax_from(turn, data)
        with take_turn(self.land, deed=('test_due', {})) as turn:
            _due(turn, {})
        self.assertEqual(self.in_town(self.land, bond.owner), to_amount(bond.coupon))
        self.ledger['anna', bond.asset], self.ledger['ben', bond.asset] = 0, to_sats(1)
        with self.assertRaisesMessage(ChainError, 'not in your wallet'):
            bond_wharf.bring_in(self.land, self.anna, bond.asset)
        bond_wharf.bring_in(self.land, self.ben, bond.asset)
        self.confirm()
        bond.refresh_from_db()
        self.assertEqual((bond.status, bond.holder.user, bond.asset), (TownBond.HERE, self.ben, ''))
        self.assertEqual(self.in_town(self.land, bond.owner), 0)
        self.assertEqual(self.in_town(self.land, self.ben), to_amount(bond.coupon))
        self.check_books(self.land)

    def test_what_cannot_leave(self):
        bond = self.bond()
        with self.assertRaisesMessage(ChainError, 'don\'t hold'):
            bond_wharf.take_out(self.land, self.ben, bond.pk)
        TownBond.objects.filter(pk=bond.pk).update(owed=1)
        with self.assertRaisesMessage(ChainError, 'behind with this bond'):
            bond_wharf.take_out(self.land, self.anna, bond.pk)


@deeds.deed('test_bond')
def _bond(turn, data):
    bond = TownBond.objects.create(
        land=turn.land, holder=turn.settler, lender=turn.settler, face=data['face'], rate=600, reference=400, coupon=bonds.coupon_of(data['face'], 600),
        weeks=data['weeks'], began=turn.now, ends=turn.now + data['weeks'] * WEEK, next_due=turn.now + WEEK)
    turn.note('bond_sold', bond=bond.pk)
    return bond


@deeds.deed('test_tax_from')
def _tax_from(turn, data):
    """Taxes from the chest of the town, where this test has coins."""
    turn.move('chest', TREASURY, COIN, data['sats'])
    turn.note('tax')


@deeds.deed('test_due')
def _due(turn, _data):
    """The first week of every bond is over."""
    for bond in TownBond.objects.filter(land=turn.land, due_count=0):
        bonds._fall_due(turn, bond)
    bonds.pay_owed(turn)


class SampleTests(BondCase):
    def test_the_game_knows_what_bonds_show(self):
        """games/frontier/tests/samples/bonds.json has the same fields, for the checks of the game."""
        import json
        from django.conf import settings
        self.weeks_of_taxes(1000)
        self.fund_quibery(10_000)
        number = self.lend(self.ann, 1000)['bond']
        self.do(self.ann, 'sell_bond', bond=number)
        self.lend(self.ann, 1000)
        shown = self.see(self.ann)['bonds']
        sample = json.loads((settings.BASE_DIR.parent / 'games/frontier/tests/samples/bonds.json').read_text())
        self.assertEqual(set(sample), set(shown))
        self.assertEqual(set(sample['terms'][0]), set(shown['terms'][0]))
        self.assertEqual(set(sample['mine'][0]), set(shown['mine'][0]))
        self.assertEqual(set(sample['quibery']), set(shown['quibery']))
        self.assertEqual(set(sample['quibery']['for_sale'][0]), set(shown['quibery']['for_sale'][0]))
