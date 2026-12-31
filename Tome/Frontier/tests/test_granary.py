from fractions import Fraction
from random import Random
from types import SimpleNamespace

from django.test import SimpleTestCase

from Frontier import granary
from Frontier.granary import SCALE, YEAR, Books
from Frontier.models import Account, Granary, Loan
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, plain, take_turn


class SumsTests(SimpleTestCase):
    def test_a_debt_is_never_less_than_what_was_lent(self):
        dice = Random(1)
        for _ in range(2000):
            sats, index = dice.randrange(1, 10 ** dice.randrange(1, 19)), SCALE + dice.randrange(SCALE * 50)
            debt = granary.owed(granary.parts_for(sats, index), index)
            self.assertIn(debt - sats, (0, 1))
            self.assertLessEqual(granary.lent(granary.parts_for(sats, index), index), debt)

    def test_interest_by_how_much_is_lent_out(self):
        def a_year(idle, out):
            return granary.rate(idle, out, Fraction(2), Fraction(12), Fraction(60))
        self.assertEqual([a_year(*pair) for pair in ((0, 0), (100, 0), (60, 40), (20, 80), (10, 90), (0, 100))],
                         [Fraction(part, 100) for part in (2, 2, 7, 12, 36, 60)])

    def test_interest_of_a_year(self):
        index = granary.grown(SCALE, Fraction(12, 100), YEAR)
        self.assertEqual(granary.owed(granary.parts_for(100 * SATS, SCALE), index), 112 * SATS)
        self.assertEqual(granary.grown(SCALE, Fraction(12, 100), 0), SCALE)
        self.assertEqual(granary.grown(SCALE, Fraction(12, 100), -5), SCALE)

    def test_saving_and_taking_out_gains_nothing(self):
        dice = Random(2)
        for _ in range(3000):
            shares, worth = dice.randrange(10 ** dice.randrange(1, 16)), dice.randrange(10 ** dice.randrange(1, 16))
            sats = dice.randrange(1, 10 ** dice.randrange(1, 16))
            some = granary.shares_for(sats, shares, worth)
            self.assertLessEqual(granary.coins_for(some, shares + some, worth + sats), sats)
            self.assertGreaterEqual((worth + sats + 1) * (shares + 1), (worth + 1) * (shares + some + 1), 'a share is never worth less')
            self.assertLessEqual(granary.coins_for(shares, shares, worth), worth)
            if shares and worth:
                least = granary.shares_to_take(min(sats, worth), shares, worth)
                self.assertGreaterEqual(granary.coins_for(least, shares, worth), min(sats, worth))

    def test_the_cut_is_a_part_of_the_interest(self):
        dice = Random(3)
        for _ in range(2000):
            shares, before = dice.randrange(1, 10 ** 15), dice.randrange(1, 10 ** 15)
            interest = dice.randrange(10 ** dice.randrange(1, 14))
            some = granary.cut_of(interest, 10, shares, before + interest)
            self.assertLessEqual(granary.coins_for(some, shares + some, before + interest), interest // 10)
            self.assertGreaterEqual((before + interest + 1) * (shares + 1), (before + 1) * (shares + some + 1))


class GranaryTests(TownCase):
    def setUp(self):
        super().setUp()
        self.ann, self.bob = self.player(coin=10_000), self.player(coin=10_000)
        self.seed = self.has('granary')

    def lend(self, settler, amount):
        """A loan straight from the granary, without the lodge."""
        with take_turn(self.land, settler) as turn:
            loan = Loan.objects.create(land=self.land, settler=turn.settler, began=turn.now)
            Books(turn).lend(loan, int(amount * SATS))
            loan.save()
            turn.note('borrow')
        return loan

    def pay(self, settler, loan, sats=None):
        with take_turn(self.land, settler) as turn:
            loan.refresh_from_db()
            books = Books(turn)
            sats = books.owed(loan) if sats is None else sats
            books.pay_in(loan, turn.me, sats)
            loan.save()
            turn.note('repay')
        return sats

    def books(self):
        with take_turn(self.land) as turn:
            return Books(turn)

    def mine(self, settler):
        return self.see(settler)['granary']['mine']

    def tearDown(self):
        row = Granary.objects.get(land=self.land)
        held = sum(Account.objects.filter(land=self.land, unit=granary.SHARE).values_list('sats', flat=True))
        self.assertEqual(row.shares, held)
        self.assertEqual(row.parts, sum(loan.parts for loan in Loan.objects.filter(land=self.land)))
        super().tearDown()

    def test_the_town_saves_first(self):
        self.assertGreater(self.seed, 0)
        self.assertEqual(self.has('chest', granary.SHARE), self.seed)
        shown = self.see()['granary']
        self.assertEqual((shown['by_town'], shown['idle'], shown['lent'], shown['mine']), (plain(self.seed), plain(self.seed), '0', None))

    def test_in_and_out(self):
        self.do(self.ann, 'save', amount='1000.5')
        self.assertEqual((self.mine(self.ann)['worth'], self.mine(self.ann)['put_in']), ('1000.5', '1000.5'))
        self.do(self.ann, 'take_savings', amount='0.5')
        self.assertEqual(self.mine(self.ann)['put_in'], '1000')
        self.wait(YEAR)
        self.assertEqual(self.mine(self.ann)['worth'], '1000', 'nothing is earned while nobody borrows')
        self.do(self.ann, 'take_savings', all=True)
        self.assertEqual(self.has(self.ann), 10_000 * SATS)
        with self.assertRaises(TownError):
            self.do(self.ann, 'take_savings', all=True)

    def test_wrong_amounts(self):
        self.do(self.ann, 'save', amount=5)
        for name in ('save', 'take_savings'):
            for wrong in ('0', '-1', 'x', None, [], {}, '1e40', 'nan', '20000', '0.000000001'):
                with self.assertRaises(TownError, msg=f'{name} {wrong}'):
                    self.do(self.ann, name, amount=wrong)
        with self.assertRaises(TownError):
            self.do(self.bob, 'take_savings', amount='1')

    def test_interest_reaches_savers_and_the_town(self):
        self.do(self.ann, 'save', amount=10_000)
        chest = self.has('chest')
        loan = self.lend(self.bob, 50_000)
        self.wait(YEAR)
        books = self.books()
        interest = books.lent - 50_000 * SATS
        self.assertGreater(interest, 0)
        earned = float(self.mine(self.ann)['earned']) * SATS
        part = 10_000 * SATS / (10_000 * SATS + self.seed)
        self.assertAlmostEqual(earned / (interest * 0.9 * part), 1, places=4)
        self.give(self.bob, coin=10_000)
        paid = self.pay(self.bob, loan)
        self.assertIn(paid - 50_000 * SATS - interest, (0, 1))
        got, dues = self.has('chest') - chest, self.has('dues:lodge')
        self.assertIn(got - dues, (0, 1))
        self.assertAlmostEqual((got + dues) / (interest / 10), 1, places=4)
        self.assertEqual(self.books().row.cut_shares, 0)
        self.do(self.ann, 'take_savings', amount='all')
        self.assertAlmostEqual(self.has(self.ann) / (10_000 * SATS + earned), 1, places=9)

    def test_what_was_shown_does_not_change_what_is_owed(self):
        """Interest is the same whether the town was looked at a thousand times or never."""
        loan = self.lend(self.bob, 10_000)
        for _ in range(20):
            self.wait(YEAR / 40)
            self.see(self.ann)
        often = self.books().owed(loan)
        self.assertEqual(Granary.objects.get(land=self.land).index, SCALE)
        used = Fraction(10_000 * SATS, self.seed)
        rate = granary.rate(self.seed - 10_000 * SATS, 10_000 * SATS, 2, 12, 60)
        self.assertEqual(rate, (2 + 10 * used / Fraction(4, 5)) / 100)
        self.assertEqual(often, granary.up((10_000 * SATS * (1 + rate / 2)).numerator, (10_000 * SATS * (1 + rate / 2)).denominator))

    def test_only_what_is_not_lent_out_can_be_taken(self):
        self.do(self.ann, 'save', amount=10_000)
        self.lend(self.bob, Fraction(self.seed, SATS) + 5_000)
        with self.assertRaisesMessage(TownError, 'Only 5000 can be taken out right now.'):
            self.do(self.ann, 'take_savings', all=True)
        self.assertEqual(self.mine(self.ann)['can_take'], '5000')
        self.do(self.ann, 'take_savings', amount=5_000)
        shown = self.see(self.ann)['granary']
        self.assertEqual((shown['rate'], shown['lent_percent'], shown['idle']), ('60', '100', '0'))
        with take_turn(self.land, self.bob) as turn, self.assertRaises(TownError):
            Books(turn).lend(SimpleNamespace(settler=turn.settler, parts=0), 1)
        self.wait(YEAR)
        self.assertGreater(self.books().worth, (self.seed + 5_000 * SATS) * 1.59)

    def test_a_loss_only_makes_shares_cheaper(self):
        self.do(self.ann, 'save', amount=10_000)
        loan = self.lend(self.bob, 50_000)
        shares, idle = self.has(self.ann, granary.SHARE), self.has('granary')
        with take_turn(self.land) as turn:
            loan.refresh_from_db()
            self.assertEqual(Books(turn).write_off(loan), 50_000 * SATS)
            loan.save()
        self.assertEqual((self.has(self.ann, granary.SHARE), self.has('granary')), (shares, idle))
        whole = self.seed + 10_000 * SATS
        self.assertEqual(self.books().worth, whole - 50_000 * SATS)
        mine = self.mine(self.ann)
        self.assertAlmostEqual(float(mine['worth']), 10_000 * (whole - 50_000 * SATS) / whole, places=4)
        self.assertEqual(self.see()['granary']['lost'], '50000')
        # Who comes later has no part in it.
        self.do(self.bob, 'save', amount=1_000)
        self.assertAlmostEqual(float(self.mine(self.bob)['worth']), 1_000, places=6)
        self.do(self.ann, 'take_savings', all=True)

    def test_saving_after_everything_was_lost(self):
        loan = self.lend(self.bob, Fraction(self.seed, SATS))
        with take_turn(self.land) as turn:
            loan.refresh_from_db()
            Books(turn).write_off(loan)
            loan.save()
        self.assertEqual(self.books().worth, 0)
        # Here one share is worth next to nothing, and so many new ones don't fit. It is refused instead of breaking.
        with self.assertRaises(TownError):
            self.do(self.ann, 'save', amount=10_000)

    def test_the_last_saver_can_leave(self):
        """Also when the town itself takes out its part, which no player can."""
        self.do(self.ann, 'save', amount='0.00000007')
        loan = self.lend(self.bob, 1_000)
        self.wait(YEAR * 3)
        self.give(self.bob, coin=1_000)
        self.pay(self.bob, loan)
        with take_turn(self.land) as turn:
            books, some = Books(turn), turn.balance('chest', granary.SHARE)
            turn.move('granary', 'chest', 'coin', granary.coins_for(some, books.shares, books.worth))
            turn.depart('chest', granary.SHARE, some)
            books.row.shares -= some
            books.save()
            turn.note('test')
        self.do(self.ann, 'take_savings', all=True)
        self.assertEqual(self.books().shares, 0)
        self.assertLessEqual(self.has('granary'), 2)
        self.do(self.bob, 'save', amount=3)
        self.assertAlmostEqual(float(self.mine(self.bob)['worth']), 3, places=6)

    def test_overpaying_cannot_make_a_share_dear(self):
        """With hardly any savings, somebody pays a lot of interest to steal the rounding of the next saver. It costs them more."""
        with take_turn(self.land) as turn:
            books, some = Books(turn), turn.balance('chest', granary.SHARE)
            turn.move('granary', 'chest', 'coin', self.seed)
            turn.depart('chest', granary.SHARE, some)
            books.row.shares = 0
            books.save()
            turn.note('test')
        self.do(self.ann, 'save', amount='0.00000001')
        with take_turn(self.land, self.ann) as turn:
            turn.move(turn.me, 'granary', 'coin', 1_000 * SATS)
            turn.note('test')
        self.do(self.bob, 'save', amount=1_500)
        self.assertGreater(float(self.mine(self.bob)['worth']), 990)
        self.do(self.ann, 'take_savings', all=True)
        self.assertLess(self.has(self.ann), 10_000 * SATS)

    def test_no_order_of_actions_gives_a_gain(self):
        """Two savers and a borrower do whatever they like. A share is only ever worth less by a loss, and all debts and coins together
        are never less than what savers and the lodge can claim."""
        dice = Random(4)
        loans, borrowers = [], [self.player(coin=50_000) for _ in range(2)]

        def price():
            books = self.books()
            self.assertLessEqual(sum(
                granary.coins_for(self.has(who, granary.SHARE), books.shares, books.worth) for who in (self.ann, self.bob, 'chest')
            ) + granary.coins_for(books.row.cut_shares, books.shares, books.worth), books.worth)
            self.assertLessEqual(books.worth, books.idle + sum(books.owed(loan) for loan in loans))
            return Fraction(books.worth + 1, books.shares + 1)

        last = price()
        for step in range(150):
            what, who = dice.randrange(6), dice.choice((self.ann, self.bob))
            sats = dice.choice((1, 7, dice.randrange(1, 100 * SATS), dice.randrange(1, 9_000 * SATS)))
            has_lost = False
            try:
                if what == 0:
                    self.do(who, 'save', amount=plain(sats))
                elif what == 1:
                    self.do(who, 'take_savings', **({'all': True} if dice.random() < 0.3 else {'amount': plain(sats)}))
                elif what == 2:
                    loans.append(self.lend(dice.choice(borrowers), Fraction(sats, SATS)))
                elif what == 3 and loans:
                    loan = dice.choice(loans)
                    loan.refresh_from_db()
                    debt = self.books().owed(loan)
                    self.pay(loan.settler, loan, min(debt, sats) if dice.random() < 0.6 else debt)
                elif what == 4:
                    self.time += dice.choice((1, 3600, 86_400 * 30))
                elif what == 5 and loans and dice.random() < 0.2:
                    loan = loans.pop(dice.randrange(len(loans)))
                    with take_turn(self.land) as turn:
                        loan.refresh_from_db()
                        has_lost = Books(turn).write_off(loan) > 0
                        loan.save()
            except TownError:
                pass
            for loan in loans:
                loan.refresh_from_db()
            now = price()
            if not has_lost:
                self.assertGreaterEqual(now, last, step)
            last = now
