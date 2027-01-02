import json
from fractions import Fraction
from random import Random
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext

from Frontier import build, granary, lodge, options, residents
from Frontier.clock import DAY, HOUR
from Frontier.granary import Books
from Frontier.models import BERRY, COIN, CRYSTAL, GOODS, TIMBER, Account, Event, Loan, Resident
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, plain, take_turn


class SumsTests(SimpleTestCase):
    def test_goods_for_a_payment(self):
        dice = Random(1)
        for _ in range(3000):
            goods = {good: dice.randrange(1, 10 ** dice.randrange(1, 15)) for good in dice.sample(GOODS, dice.randrange(1, 4))}
            prices = {good: Fraction(dice.randrange(1, 10 ** 6), 10 ** 6) for good in GOODS}
            value = lodge._value(goods, prices)
            if not value:
                continue
            debt = dice.randrange(1, value * 2)
            sats = dice.randrange(1, lodge.most_to_pay(debt, value, 100) + 1)
            gets = lodge.goods_for(sats, goods, value)
            self.assertTrue(all(0 <= gets[good] <= goods[good] for good in goods))
            self.assertLessEqual(lodge._value(gets, prices), sats * Fraction(105, 100) + 3 * len(goods) + 1)
            self.assertLessEqual(sats, debt)

    def test_paying_all_that_is_possible_always_comes_to_an_end(self):
        """However deep a loan is under water, rivals can clear it: it is paid, or all goods are gone."""
        dice = Random(2)
        for _ in range(500):
            goods, prices = {BERRY: dice.randrange(1, 10 ** 13)}, {BERRY: Fraction(dice.randrange(1, 100), 50)}
            debt = max(1, lodge._value(goods, prices) * dice.randrange(76, 300) // 100)
            for _step in range(200):
                value = lodge._value(goods, prices)
                if not debt or not goods[BERRY] or not lodge.is_over(debt, value, 75):
                    break
                sats = max(1, lodge.most_to_pay(debt, value, 20 * SATS))
                goods = {BERRY: goods[BERRY] - lodge.goods_for(sats, goods, value)[BERRY]}
                debt -= min(debt, sats)
            else:
                self.fail('It goes on for ever.')

    def test_the_price_of_a_quib_falls_evenly(self):
        self.assertEqual([lodge.sale_price(1000, 800, hour, 24) for hour in (-1, 0, 12, 24, 99)], [1000, 1000, 900, 800, 800])
        self.assertEqual([lodge.sale_price(1000, 1200, hour, 24) for hour in (0, 12, 24, 99)], [1000, 550, 100, 100])
        self.assertEqual(lodge.sale_price(0, 5, 99, 24), 1)
        dice = Random(3)
        for _ in range(500):
            worth, debt = dice.randrange(1, 10 ** 12), dice.randrange(1, 10 ** 12)
            prices = [lodge.sale_price(worth, debt, passed, 100) for passed in range(0, 120, 7)]
            self.assertEqual(prices, sorted(prices, reverse=True))
            self.assertGreaterEqual(prices[-1], 1)

    def test_when_it_gets_into_trouble(self):
        dice = Random(4)
        for _ in range(2000):
            sats, others, debt = dice.randrange(SATS, 10 ** 13), dice.randrange(10 ** 10), dice.randrange(1, 10 ** 12)
            below = lodge.falls_below(debt, others, sats, 75)
            if below is None:
                self.assertFalse(lodge.is_over(debt, others, 75))
                continue
            self.assertFalse(lodge.is_over(debt, others + Fraction(below * sats, SATS), 75))
            self.assertTrue(lodge.is_over(debt, others + Fraction((below - 1) * sats, SATS), 75))

    def test_days_until_interest_does_it(self):
        self.assertEqual(lodge.days_left(50, 100, 75, Fraction(1, 2)), 365)
        self.assertEqual(lodge.days_left(80, 100, 75, Fraction(1, 2)), 0)
        self.assertIsNone(lodge.days_left(0, 100, 75, Fraction(1, 2)))
        self.assertIsNone(lodge.days_left(50, 100, 75, Fraction(0)))


class LodgeTests(TownCase):

    def setUp(self):
        super().setUp()
        self.prices = {BERRY: Fraction(2, 100), TIMBER: Fraction(5, 100), CRYSTAL: Fraction(25, 100)}
        for name in ('safe_price', 'held_price'):
            self.make_up(f'Frontier.watch.{name}', lambda land, good: self.prices[good])
        self.ann, self.bob = self.player(coin=1_000, berry=10_000), self.player(coin=10_000)

    def tearDown(self):
        """The books agree with the loans, and nothing is left behind a loan that is over."""
        for land in {self.land}:
            row = granary.Granary.objects.get(land=land)
            running = Loan.objects.filter(land=land, status__in=Loan.RUNNING)
            self.assertEqual(row.parts, sum(loan.parts for loan in running))
            self.assertFalse(Loan.objects.filter(land=land).exclude(status__in=Loan.RUNNING).exclude(parts='0').exists())
            open_owners = {loan.owner for loan in running}
            for owner in Account.objects.filter(land=land, owner__startswith='pledge:', sats__gt=0).values_list('owner', flat=True):
                self.assertIn(owner, open_owners)
            held = set(Resident.objects.filter(land=land).exclude(hold='').values_list('pk', flat=True))
            self.assertEqual(held, {loan.resident_id for loan in running if loan.resident_id})
        super().tearDown()

    def refused(self, sentence, settler, name, **data):
        with self.assertRaisesMessage(TownError, sentence):
            self.do(settler, name, **data)

    def loan(self, settler=None):
        return self.see(settler or self.ann)['lodge']['loans'][0]

    def other(self, settler=None):
        found = self.see(settler or self.bob)['lodge']['others']
        return found[0] if found else None

    def on_berries(self, amount=100):
        """10,000 berries count for 200 coins."""
        return self.do(self.ann, 'borrow', amount=amount, goods={BERRY: '10000'})['result']['loan']

    def on_quib(self, amount=50, rarity=0, **more):
        quib = self.quib(self.ann, rarity=rarity)
        return quib, self.do(self.ann, 'borrow', amount=amount, resident=quib.pk, **more)['result']['loan']

    def fall_into_trouble(self, loan):
        """A quib alone only gets there by years of interest. So make the debt larger, as if they had passed."""
        with take_turn(self.land) as turn:
            books, row = Books(turn), Loan.objects.get(pk=loan)
            more = row.parts * 8 // 10
            books.row.parts += more
            row.parts += more
            row.save()
            books.save()

    # ---------- Borrowing and paying back ----------

    def test_goods_as_security(self):
        loan = self.on_berries()
        self.assertEqual((self.has(self.ann), self.has(self.ann, BERRY), self.has(f'pledge:{loan}', BERRY)), (1_100 * SATS, 0, 10_000 * SATS))
        shown = self.loan()
        self.assertEqual((shown['status'], shown['security_worth'], shown['falls_below']), ('good', '200', {BERRY: '0.01333334'}))
        self.assertIn(shown['used_percent'], (50.0, 50.1))
        self.wait(30 * DAY)
        self.assertGreater(float(self.loan()['interest']), 0)
        self.do(self.ann, 'repay', loan=loan, amount=40)
        self.assertAlmostEqual(float(self.loan()['owed']), 60, places=0)
        self.assertTrue(self.do(self.ann, 'repay', loan=loan, all=True)['result']['is_paid'])
        self.assertEqual((self.has(self.ann, BERRY), self.see(self.ann)['lodge']['loans']), (10_000 * SATS, []))
        self.assertLess(self.has(self.ann), 1_000 * SATS)
        self.refused('That loan is not open any more.', self.ann, 'repay', loan=loan, all=True)

    def test_a_quib_as_security_keeps_its_job_but_not_a_second_loan(self):
        quib, loan = self.on_quib()
        quib.refresh_from_db()
        self.assertEqual(quib.hold, 'pledged')
        self.refused('already security', self.ann, 'borrow', amount=1, resident=quib.pk)
        residents.check_free(quib)
        self.do(self.ann, 'repay', loan=loan, amount='all')
        quib.refresh_from_db()
        self.assertEqual(quib.hold, '')

    def test_what_a_quib_counts_for(self):
        for rarity, worth in enumerate((100, 200, 500, 1500, 5000)):
            self.refused(f'up to {worth // 2}.', self.ann, 'borrow', amount=worth, resident=self.quib(self.ann, rarity=rarity).pk)

    def test_too_much(self):
        quib = self.quib(self.ann)
        self.refused('up to 50.', self.ann, 'borrow', amount='50.00000001', resident=quib.pk)
        self.refused('up to 100.', self.ann, 'borrow', amount=101, goods={BERRY: 10_000})
        self.refused('up to 150.', self.ann, 'borrow', amount=151, resident=quib.pk, goods={BERRY: 10_000})
        self.refused('Choose a quib or goods', self.ann, 'borrow', amount=1)
        self.refused('smallest loan is 1.', self.ann, 'borrow', amount='0.5', resident=quib.pk)
        self.refused('You have only 10000 Berry', self.ann, 'borrow', amount=1, goods={BERRY: 10_001})
        self.assertEqual(Loan.objects.count(), 0)

    def test_nonsense(self):
        quib, loan = self.on_quib()
        mine, theirs = self.quib(self.ann), self.quib(self.bob)
        helper = residents.add_helper(self.ann)
        wrong_ids = (None, '', 'x', str(mine.pk), [], {}, 0, -1, 1.5, True, 10 ** 30, 1e300, float('inf'), float('nan'))
        for wrong in wrong_ids:
            if wrong is not None:
                with self.assertRaises(TownError):
                    self.do(self.ann, 'borrow', amount=10, resident=wrong)
            for name in ('repay', 'add_security', 'take_security', 'pay_off', 'buy_quib'):
                with self.assertRaises(TownError, msg=f'{name} {wrong}'):
                    self.do(self.ann, name, loan=wrong, amount=1, goods={BERRY: 1}, most=1)
        for wrong in (theirs.pk, helper.pk):
            with self.assertRaises(TownError):
                self.do(self.ann, 'borrow', amount=1, resident=wrong)
        for goods in ('x', [1], {COIN: 5}, {'x': 1}, {BERRY: -1}, {BERRY: 'x'}, {BERRY: []}, {'~granary': 5}, 7):
            for name in ('borrow', 'add_security', 'take_security'):
                with self.assertRaises(TownError, msg=f'{name} {goods}'):
                    self.do(self.ann, name, loan=loan, amount=1, goods=goods)
        for name in ('repay', 'add_security', 'take_security'):
            with self.assertRaises(TownError):
                self.do(self.bob, name, loan=loan, amount=1, goods={BERRY: 1}, resident=True)
        self.refused('not in this loan', self.ann, 'take_security', loan=loan, resident=mine.pk)
        self.refused('not in trouble', self.bob, 'pay_off', loan=loan, amount=1)
        self.refused('not for sale', self.bob, 'buy_quib', loan=loan, most=1_000)
        self.assertEqual(self.do(self.ann, 'loan_quote', amount=[], resident='x', goods=3)['result']['problem'], 'That quib is not in your town.')

    def test_a_number_of_loans_at_most(self):
        for _ in range(lodge.MOST_LOANS):
            self.do(self.ann, 'borrow', amount=1, goods={BERRY: 100})
        self.refused('You already have 12 loans.', self.ann, 'borrow', amount=1, goods={BERRY: 100})

    def test_no_price_no_loan(self):
        loan = self.on_berries()
        self.prices[BERRY] = None
        self.refused('Berry has no price right now', self.ann, 'borrow', amount=1, goods={BERRY: 1})
        self.refused('no price right now', self.ann, 'take_security', loan=loan, goods={BERRY: 1})
        self.refused('no price for these goods', self.bob, 'pay_off', loan=loan, amount=1)
        shown = self.loan()
        self.assertEqual((shown['status'], shown['security_worth'], self.other()), ('good', None, None))
        self.do(self.ann, 'repay', loan=loan, all=True)

    def test_a_quote_is_what_borrow_does(self):
        quib = self.quib(self.ann)
        asked = {'resident': quib.pk, 'goods': {BERRY: '10000'}}
        quote = self.do(self.ann, 'loan_quote', **asked)['result']
        self.assertEqual((quote['security'], quote['most'], quote['falls_below']), ('300', '150', {}))
        quote = self.do(self.ann, 'loan_quote', amount='151', **asked)['result']
        self.assertTrue(quote['is_too_much'])
        quote = self.do(self.ann, 'loan_quote', amount='150', **asked)['result']
        self.assertEqual((quote['is_too_much'], quote['falls_below'], self.has(self.ann, BERRY)), (False, {BERRY: '0.01'}, 10_000 * SATS))
        self.do(self.ann, 'borrow', amount='150', **asked)
        shown = self.loan()
        self.assertEqual(shown['days'], quote['days'])
        self.assertAlmostEqual(float(shown['per_day']), float(quote['per_day']), places=6)
        self.prices[BERRY] = Fraction(1, 100)
        self.assertEqual(self.loan()['status'], 'good')
        self.wait(1)
        self.assertEqual(self.loan()['status'], 'sale')

    def test_adding_and_taking_security(self):
        loan = self.on_berries(50)
        quib = self.quib(self.ann)
        self.refused('Choose what to add.', self.ann, 'add_security', loan=loan)
        self.do(self.ann, 'add_security', loan=loan, resident=quib.pk)
        self.refused('already a quib', self.ann, 'add_security', loan=loan, resident=self.quib(self.ann).pk)
        self.assertEqual(self.loan()['security_worth'], '300')
        self.wait(1)
        self.refused('You owe 50.0000', self.ann, 'take_security', loan=loan, goods={BERRY: 10_000})
        self.refused('not that much', self.ann, 'take_security', loan=loan, goods={BERRY: 10_001})
        self.refused('not that much', self.ann, 'take_security', loan=loan, goods={TIMBER: 1})
        self.do(self.ann, 'take_security', loan=loan, goods={BERRY: 9_000})
        self.refused('What stays here', self.ann, 'take_security', loan=loan, resident=True)
        self.do(self.ann, 'add_security', loan=loan, goods={BERRY: 9_000})
        self.do(self.ann, 'take_security', loan=loan, resident=quib.pk)
        self.assertEqual((self.loan()['security_worth'], self.loan()['resident']), ('200', None))

    def test_what_the_screen_offers_to_take_back_can_be_taken(self):
        quib, loan = self.on_quib(60, goods={BERRY: 5_000})
        self.wait(DAY)
        shown = self.loan()
        self.assertEqual((shown['can_take_quib'], 0 < float(shown['can_take'][BERRY]) < 5_000), (False, True))
        self.do(self.ann, 'take_security', loan=loan, goods=shown['can_take'])
        with self.assertRaises(TownError):
            self.do(self.ann, 'take_security', loan=loan, goods={BERRY: 1})
        self.do(self.ann, 'repay', loan=loan, amount=45)
        self.do(self.ann, 'add_security', loan=loan, goods={BERRY: 2_000})
        self.assertTrue(self.loan()['can_take_quib'])
        self.do(self.ann, 'take_security', loan=loan, resident=True)

    def test_the_savings_can_run_out(self):
        with take_turn(self.land) as turn:
            turn.move('granary', 'chest', COIN, turn.balance('granary') - 30 * SATS)
            turn.note('test')
        self.refused('The savings have only 30 left', self.ann, 'borrow', amount=50, goods={BERRY: 10_000})
        quote = self.do(self.ann, 'loan_quote', goods={BERRY: 10_000})['result']
        self.assertTrue(quote['savings_are_short'])
        self.assertEqual((quote['most'], quote['cash_reserved']), ('24', '6'))
        self.refused('To keep savings available', self.ann, 'borrow', amount=30, goods={BERRY: 10_000})
        self.do(self.ann, 'borrow', amount=24, goods={BERRY: 10_000})
        self.assertEqual(self.see()['granary']['idle'], '6')
        # Real savings growing by 30 allow another 24 of new credit, not all 30.
        with take_turn(self.land) as turn:
            turn.move('chest', 'granary', COIN, 30 * SATS)
            turn.note('test')
        quote = self.do(self.ann, 'loan_quote', goods={BERRY: 10_000})['result']
        self.assertEqual((quote['credit_room'], quote['cash_reserved']), ('24', '12'))

    # ---------- Goods in trouble ----------

    def test_a_rival_pays_off_half_at_a_time(self):
        loan = self.on_berries()
        self.prices[BERRY] = Fraction(13, 1000)
        self.assertEqual(self.loan()['status'], 'trouble')
        self.refused('your own loan', self.ann, 'pay_off', loan=loan, amount=1)
        shown = self.other()
        self.assertEqual((shown['can_pay_off'], shown['resident'], 'settler' in shown), (True, None, False))
        self.assertAlmostEqual(float(shown['most_to_pay']), 50, places=4)
        done = self.do(self.bob, 'pay_off', loan=loan, amount=5_000)['result']
        self.assertAlmostEqual(float(done['paid']), 50, places=4)
        self.assertAlmostEqual(float(done['goods'][BERRY]) * 0.013, 52.5, places=3)
        self.assertEqual(self.has(self.bob, BERRY), int(float(done['goods'][BERRY]) * SATS + 0.5))
        self.assertEqual(self.loan()['status'], 'good')
        self.refused('not in trouble any more', self.bob, 'pay_off', loan=loan, amount=1)
        told = Event.objects.get(kind='loan_paid_off')
        self.assertEqual((told.settler, told.data['loan']), (self.ann, loan))

    def test_a_small_loan_is_paid_off_at_once_and_the_rest_goes_back(self):
        loan = self.do(self.ann, 'borrow', amount=20, goods={BERRY: 2_000})['result']['loan']
        self.prices[BERRY] = Fraction(13, 1000)
        with self.assertRaises(TownError):
            self.do(self.bob, 'pay_off', loan=loan, amount='0')
        self.do(self.bob, 'pay_off', loan=loan, amount=11)
        self.prices[BERRY] = Fraction(10, 1000)
        done = self.do(self.bob, 'pay_off', loan=loan, amount=100)['result']
        self.assertAlmostEqual(float(done['paid']), 9, places=4)
        self.assertEqual(Loan.objects.get(pk=loan).status, 'paid')
        self.assertEqual(self.has(self.ann, BERRY) + self.has(self.bob, BERRY), 10_000 * SATS)

    def test_a_debt_without_security_is_a_loss_for_the_savings(self):
        self.do(self.bob, 'save', amount=1_000)
        loan = self.on_berries()
        self.prices[BERRY] = Fraction(5, 1000)
        for _ in range(9):
            if self.other():
                self.do(self.bob, 'pay_off', loan=loan, amount=1_000)
        self.assertEqual((Loan.objects.get(pk=loan).status, self.has(self.bob, BERRY)), ('lost', 10_000 * SATS))
        lost = float(self.see()['granary']['lost'])
        self.assertAlmostEqual(lost, 100 - 50 / 1.05, places=4)
        self.assertLess(float(self.see(self.bob)['granary']['mine']['worth']), 1_000)
        self.assertEqual((self.see()['lodge']['others'], self.has(self.ann, BERRY)), ([], 0))

    def test_several_goods_go_together(self):
        self.give(self.ann, crystal=400)
        loan = self.do(self.ann, 'borrow', amount=150, goods={BERRY: 10_000, CRYSTAL: 400})['result']['loan']
        self.prices[BERRY] = Fraction(9, 1000)
        done = self.do(self.bob, 'pay_off', loan=loan, amount=19)['result']
        self.assertAlmostEqual(float(done['goods'][BERRY]) / float(done['goods'][CRYSTAL]), 25, places=5)

    # ---------- A quib in trouble ----------

    def test_a_quib_in_debt_is_for_sale_at_once(self):
        quib, loan = self.on_quib()
        self.wait(DAY)
        self.assertEqual((self.loan()['status'], self.loan()['is_close']), ('good', False))
        self.refused('not for sale', self.bob, 'buy_quib', loan=loan, most=1_000)
        self.fall_into_trouble(loan)
        self.wait(1)
        quib.refresh_from_db()
        shown, other = self.loan(), self.other()
        self.assertEqual((quib.hold, shown['status'], shown['left']), ('for_sale', 'sale', DAY))
        with self.assertRaises(TownError):
            residents.check_free(quib)
        self.assertEqual((other['price'], other['resident']['id'], other['resident']['doing'], other['can_pay_off']), ('100', quib.pk, {}, False))
        self.refused('your own quib', self.ann, 'buy_quib', loan=loan, most=1_000)
        self.wait(12 * HOUR)
        price = float(self.other()['price'])
        self.assertAlmostEqual(price, 95, places=1)
        self.refused('The price is', self.bob, 'buy_quib', loan=loan, most=94)
        before, chest = self.has(self.ann), self.has('chest')
        owed = float(self.loan()['owed'])
        self.do(self.bob, 'buy_quib', loan=loan, most=self.other()['most'])
        quib.refresh_from_db()
        self.assertEqual((quib.settler, quib.hold, Loan.objects.get(pk=loan).status), (self.bob, '', 'paid'))
        self.assertAlmostEqual((self.has(self.ann) - before) / SATS, price * 0.95 - owed, places=3)
        self.assertGreater(self.has('chest') - chest, price * 0.05 * SATS - 10)
        self.refused('not open any more', self.bob, 'buy_quib', loan=loan, most=1_000)
        self.assertEqual((self.other(), self.see(self.ann)['lodge']['loans']), (None, []))

    def test_paying_stops_the_sale(self):
        quib, loan = self.on_quib()
        self.fall_into_trouble(loan)
        self.wait(DAY)
        quib.refresh_from_db()
        self.assertEqual(quib.hold, 'for_sale')
        self.do(self.ann, 'repay', loan=loan, amount=20)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, self.loan()['status'], self.other()), ('pledged', 'good', None))
        self.refused('not for sale', self.bob, 'buy_quib', loan=loan, most=1_000)
        self.fall_into_trouble(loan)
        self.wait(0)
        self.assertEqual(self.loan()['left'], DAY, 'a new sale starts at the top')
        self.give(self.ann, berry=1)
        self.do(self.ann, 'add_security', loan=loan, goods={BERRY: 10_000})
        self.assertEqual(self.loan()['status'], 'good')
        self.do(self.ann, 'repay', loan=loan, all=True)
        quib.refresh_from_db()
        self.assertEqual(quib.hold, '')

    def test_a_quib_for_sale_can_be_taken_out_for_enough_goods(self):
        quib, loan = self.on_quib()
        self.fall_into_trouble(loan)
        self.wait(DAY)
        self.give(self.ann, crystal=1_000)
        self.do(self.ann, 'add_security', loan=loan, goods={CRYSTAL: 1_000})
        self.do(self.ann, 'take_security', loan=loan, resident=True)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, self.loan()['resident'], self.loan()['status']), ('', None, 'good'))

    def test_nobody_came_for_days(self):
        quib, loan = self.on_quib()
        self.fall_into_trouble(loan)
        self.wait(1)
        self.wait(10 * DAY)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, self.other()['left']), ('for_sale', 0))
        self.assertAlmostEqual(float(self.other()['price']), float(self.other()['owed']), places=6)
        self.do(self.bob, 'buy_quib', loan=loan, most=self.other()['most'])
        self.assertEqual(Loan.objects.get(pk=loan).status, 'paid')
        self.assertEqual(self.see()['granary']['lost'], '0')

    def test_a_quib_that_is_worth_less_than_its_loan(self):
        quib, loan = self.on_quib()
        self.fall_into_trouble(loan)
        self.fall_into_trouble(loan)
        self.wait(0)
        self.wait(2 * DAY)
        self.assertEqual(self.other()['price'], '10')
        self.do(self.bob, 'buy_quib', loan=loan, most=10)
        self.assertEqual(Loan.objects.get(pk=loan).status, 'lost')
        self.assertGreater(float(self.see()['granary']['lost']), 100)

    def test_a_quib_with_goods(self):
        """Rivals can pay for the goods while the quib is for sale. Once that is enough it is free. After a sale the goods stay behind the rest."""
        quib, loan = self.on_quib(150, goods={BERRY: 10_000})
        self.prices[BERRY] = Fraction(5, 1000)
        self.wait(0)
        self.assertEqual((self.loan()['status'], self.other()['can_pay_off']), ('sale', True))
        self.wait(2 * DAY)
        self.assertEqual(self.other()['price'], '10')
        self.do(self.bob, 'buy_quib', loan=loan, most=100)
        shown = self.loan()
        self.assertEqual((shown['status'], shown['resident'], shown['goods']), ('trouble', None, {BERRY: '10000'}))
        while self.other():
            self.do(self.bob, 'pay_off', loan=loan, amount=1_000)
        self.assertEqual(Loan.objects.get(pk=loan).status, 'lost')

    def test_without_a_price_nothing_is_sold(self):
        quib, loan = self.on_quib(150, goods={BERRY: 10_000})
        self.prices[BERRY] = Fraction(5, 1000)
        self.prices[BERRY] = None
        self.wait(2 * DAY)
        self.assertEqual(self.loan()['status'], 'good')
        self.prices[BERRY] = Fraction(2, 100)
        self.wait(0)
        self.assertEqual(self.loan()['status'], 'good')

    def test_staff_hear_when_loans_lose_their_price(self):
        from Settings import alerts
        self.on_berries()
        self.assertEqual(alerts.frontier_loan_prices(), [])
        self.prices[BERRY] = None
        [problem] = alerts.frontier_loan_prices()
        self.assertEqual(problem.key, f'frontier:prices:{self.land.pk}')
        self.assertIn(f'1 running loan is secured by goods with no price in the Quib Frontier town {self.land.title}', problem.message)
        self.assertIn(f'testnet): {BERRY}.', problem.message)
        # A quib alone needs no market price.
        quib, _loan = self.on_quib(20)
        self.assertIn('1 running loan is', alerts.frontier_loan_prices()[0].message)
        self.prices[BERRY] = Fraction(2, 100)
        self.assertEqual(alerts.frontier_loan_prices(), [])

    def test_room_for_it(self):
        _quib, loan = self.on_quib()
        self.fall_into_trouble(loan)
        self.wait(0)
        self.wait(DAY)
        with patch.object(build, 'room', lambda settler: 0, create=True):
            self.assertFalse(self.see(self.bob)['lodge']['has_room'])
            self.refused('no room', self.bob, 'buy_quib', loan=loan, most=1_000)

    # ---------- What it was doing ----------

    def give_job(self, quib, *args, **data):
        with take_turn(self.land) as turn:
            residents.give_job(turn, quib, *args, **data)

    def test_a_quib_at_sea_is_sold_and_comes_home_to_its_new_owner(self):
        quib, loan = self.on_quib()
        self.give_job(quib, Resident.VOYAGE, self.time + 3 * DAY)
        self.fall_into_trouble(loan)
        self.wait(1)
        self.do(self.bob, 'buy_quib', loan=loan, most=100)
        quib.refresh_from_db()
        self.assertEqual((quib.settler, quib.hold, quib.job), (self.bob, '', 'voyage'))
        self.wait(3 * DAY)
        quib.refresh_from_db()
        self.assertEqual(quib.job, '')

    def test_a_ship_that_waits_goes_without_it(self):
        quib, loan = self.on_quib()
        self.give_job(quib, Resident.VOYAGE)
        self.fall_into_trouble(loan)
        self.wait(1)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, quib.job), ('for_sale', ''))

    def test_a_guard_is_called_back(self):
        quib, loan = self.on_quib()
        self.do(self.ann, 'guard', resident=quib.pk)
        self.fall_into_trouble(loan)
        self.wait(1)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, quib.job, self.loan()['status']), ('for_sale', 'standing_down', 'sale'))

    # ---------- In time ----------

    def test_a_loan_has_to_be_paid_in_time(self):
        quib, loan = self.on_quib()
        self.wait(24 * DAY)
        self.assertEqual((self.loan()['status'], self.loan()['is_close'], self.loan()['due']), ('good', True, 6 * DAY))
        self.wait(6 * DAY)
        shown = self.loan()
        self.assertEqual((shown['status'], shown['is_late'], shown['to_be_good']), ('sale', True, shown['owed']))
        self.do(self.ann, 'repay', loan=loan, amount=40)
        self.assertEqual(self.loan()['status'], 'sale')
        self.do(self.ann, 'repay', loan=loan, all=True)
        quib.refresh_from_db()
        self.assertEqual(quib.hold, '')

    def test_others_clear_a_late_loan_on_goods(self):
        loan = self.on_berries(50)
        self.wait(30 * DAY)
        while self.other():
            self.do(self.bob, 'pay_off', loan=loan, amount=1_000)
        self.assertEqual(Loan.objects.get(pk=loan).status, 'paid')
        self.assertGreater(self.has(self.ann, BERRY), 7_000 * SATS)

    def test_a_town_can_lend_without_an_end(self):
        self.land = self.open_land(loan_days=0)
        self.ann = self.player()
        self.on_quib()
        self.wait(400 * DAY)
        self.assertEqual((self.loan()['status'], self.loan()['due']), ('good', None))

    def test_no_more_security_than_the_market_could_take(self):
        self.give(self.ann, crystal=100_000)
        self.refused('the market is too small', self.ann, 'borrow', amount=1, goods={CRYSTAL: 70_000})
        self.do(self.ann, 'borrow', amount=1, goods={CRYSTAL: 60_000})
        self.refused('the market is too small', self.ann, 'borrow', amount=1, goods={CRYSTAL: 10_000})

    # ---------- Earning ----------

    def earn(self, settler, coins):
        with take_turn(self.land) as turn:
            turn.move('chest', settler.owner, COIN, coins * SATS)
            turn.earn(settler, coins * SATS)
            turn.note('test')
        return turn

    def test_what_is_earned_pays_the_debt_first(self):
        quib, loan = self.on_quib()
        before = self.has(self.ann)
        turn = self.earn(self.ann, 20)
        self.assertEqual((self.has(self.ann), self.loan()['owed'], turn.repaid), (before, '30', {self.ann.pk: 20 * SATS}))
        self.earn(self.bob, 20)
        self.assertEqual((self.has(self.bob), self.loan()['owed']), (10_020 * SATS, '30'))
        self.earn(self.ann, 50)
        quib.refresh_from_db()
        self.assertEqual((self.has(self.ann) - before, Loan.objects.get(pk=loan).status, quib.hold), (20 * SATS, 'paid', ''))

    def test_the_loan_in_trouble_comes_first(self):
        self.on_berries(100)
        quib, second = self.on_quib()
        self.fall_into_trouble(second)
        self.wait(0)
        self.earn(self.ann, 30)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, [one['owed'] for one in self.see(self.ann)['lodge']['loans']]), ('pledged', ['100', '60']))

    def test_selling_goods_pays_the_debt(self):
        self.give(self.ann, timber=1_000)
        self.on_quib()
        before = self.has(self.ann)
        result = self.do(self.ann, 'trade', good=TIMBER, side='sell', amount='100', least='0.00000001')['result']
        self.assertEqual((self.has(self.ann), result['to_loans']), (before, result['get']))
        self.assertAlmostEqual(float(self.loan()['owed']), 50 - float(result['get']), places=6)
        self.assertNotIn('to_loans', self.do(self.bob, 'trade', good=TIMBER, side='buy', amount='1', least='0.00000001')['result'])

    def test_wages_pay_the_debt(self):
        guard = self.quib(self.ann)
        self.on_quib()
        before = self.has(self.ann)
        self.do(self.ann, 'guard', resident=guard.pk)
        self.wait(DAY)
        self.do(self.ann, 'collect_wages')
        self.assertEqual(self.has(self.ann), before)
        self.assertLess(float(self.loan()['owed']), 50)

    def test_a_town_can_leave_it_to_the_borrower(self):
        self.land = self.open_land(repay_first=0)
        self.ann = self.player(coin=1_000)
        self.on_quib()
        before = self.has(self.ann)
        self.earn(self.ann, 20)
        self.assertEqual((self.has(self.ann) - before, self.loan()['owed']), (20 * SATS, '50'))

    def test_gathering_ends_and_nothing_is_lost(self):
        self.is_real = False  # work.end_early() is made up here, for a game that may call one home early one day
        quib, loan = self.on_quib()
        with take_turn(self.land) as turn:
            turn.move('wild', f'trip:{quib.pk}', BERRY, 100 * SATS)
            turn.note('test')
            residents.give_job(turn, quib, Resident.GATHER, turn.now + HOUR, good=BERRY, sats='100')
        self.fall_into_trouble(loan)
        with patch('Frontier.work.end_early', lambda turn, resident: self.end_early(turn, resident), create=True):
            self.wait(1)
        quib.refresh_from_db()
        self.assertEqual((quib.hold, quib.job, self.has(f'trip:{quib.pk}', BERRY)), ('for_sale', '', 0))
        self.assertEqual(self.has(self.ann, BERRY), 10_100 * SATS)

    def end_early(self, turn, resident):
        turn.move(f'trip:{resident.pk}', resident.settler.owner, BERRY, turn.balance(f'trip:{resident.pk}', BERRY))
        residents.end_job(resident, turn.now)
        turn.note('called_home', settler=resident.settler)

    # ---------- The whole ----------

    def test_options(self):
        with self.assertRaises(options.OptionError):
            options.read({'borrow_percent': 80, 'limit_percent': 75})
        with self.assertRaises(options.OptionError):
            options.read({'rate_low': 20, 'rate_middle': 10})

    def test_the_sample_of_the_game_has_what_the_site_says(self):
        samples = settings.BASE_DIR.parent / 'games/frontier/tests/samples'
        self.on_berries()
        self.on_quib()
        self.do(self.ann, 'save', amount=1)
        _quib, theirs = self.on_quib()
        self.fall_into_trouble(theirs)
        self.wait(0)
        self.wait(DAY)
        self.prices[BERRY] = Fraction(13, 1000)
        mine, others = self.see(self.ann), self.see(self.bob)['lodge']['others']
        lodge_sample, granary_sample = (json.loads((samples / f'{name}.json').read_text()) for name in ('lodge', 'granary'))
        self.assertEqual(set(lodge_sample), set(mine['lodge']))
        self.assertEqual(set(lodge_sample['loans'][0]), set(next(one for one in mine['lodge']['loans'] if one['status'] == 'good')))
        self.assertEqual((set(granary_sample), set(granary_sample['mine'])), (set(mine['granary']), set(mine['granary']['mine'])))
        for status in ('sale', 'trouble'):
            shown, sample = (next(one for one in found if one['status'] == status) for found in (others, lodge_sample['others']))
            self.assertEqual(set(sample), set(shown))

    def test_hundreds_of_loans_stay_cheap(self):
        with take_turn(self.land) as turn:
            for number in range(300):
                quib = Resident.objects.create(land=self.land, settler=self.ann, status=Resident.HERE, hold='pledged')
                loan = Loan.objects.create(land=self.land, settler=self.ann, resident=quib, worth=100 * SATS, began=turn.now)
                loan.settler = self.ann
                Books(turn).lend(loan, 40 * SATS)
                loan.save()
            turn.note('test')
        with take_turn(self.land) as turn, CaptureQueriesContext(connection) as asked:
            lodge.tick(turn)
        self.assertLess(len(asked), 8)

    def test_a_long_random_game(self):
        """Whatever three players do with jumping prices, the books agree (see tearDown) and the savings never claim more than there is."""
        dice, cat = Random(7), self.player()
        players = (self.ann, self.bob, cat)
        for player in players:
            self.give(player, coin=20_000, berry=50_000, timber=50_000, crystal=50_000)
            for _ in range(2):
                self.quib(player, rarity=dice.randrange(3))
        done = {}
        for _step in range(300):
            player, name = dice.choice(players), dice.choice(
                ('borrow', 'borrow', 'repay', 'add_security', 'take_security', 'pay_off', 'pay_off', 'buy_quib', 'buy_quib', 'save', 'take_savings', 'wait', 'wait', 'price'))
            loans = list(Loan.objects.filter(status__in=Loan.RUNNING))
            if name in ('repay', 'add_security', 'take_security') and dice.random() < 0.9:
                loans = [loan for loan in loans if loan.settler_id == player.pk]
            loan = dice.choice(loans).pk if loans else 1
            if name in ('buy_quib', 'pay_off'):
                loan = next((one['id'] for one in self.see(player)['lodge']['others'] if one.get('can_pay_off' if name == 'pay_off' else 'price')), loan)
            quib = dice.choice([None, None, None, *player.residents.values_list('pk', flat=True)])
            goods = {good: dice.randrange(1, 3_000) for good in dice.sample(GOODS, dice.randrange(0, 3))}
            amount = plain(dice.randrange(SATS, 50 * SATS) if dice.random() < 0.8 else dice.randrange(1, 10 ** 12))
            try:
                if name == 'wait':
                    self.wait(dice.choice((1, HOUR, DAY, DAY, 2 * DAY, 40 * DAY)))
                elif name == 'price':
                    good = dice.choice(GOODS)
                    self.prices[good] = dice.choice((None, *[Fraction(dice.choice((2, 5, 20, 60)), 1000)] * 9))
                elif name == 'borrow':
                    if dice.random() < 0.8:
                        amount = self.do(player, 'loan_quote', resident=quib, goods=goods)['result'].get('most')
                    self.do(player, name, amount=amount, resident=quib, goods=goods)
                elif name == 'buy_quib':
                    self.do(player, name, loan=loan, most=100_000)
                elif name in ('save', 'take_savings'):
                    self.do(player, name, amount=amount)
                else:
                    self.do(player, name, loan=loan, amount=amount, resident=quib, goods=goods, all=dice.random() < 0.3)
                done[name] = done.get(name, 0) + 1
            except TownError:
                pass
        for name in ('borrow', 'repay', 'add_security', 'pay_off', 'save'):
            self.assertIn(name, done)
        with take_turn(self.land) as turn:
            books = Books(turn)
            self.assertLessEqual(books.worth, books.idle + sum(books.owed(loan) for loan in Loan.objects.filter(status__in=Loan.RUNNING)))
