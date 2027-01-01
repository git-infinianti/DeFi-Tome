"""Debt is paid back first (FRONTIER.md): what a player gets for goods, certificates and quibs, treasure and interest goes to their open
loans before it reaches the purse (turn.earn, option repay_first). Coins that they brought or saved are not touched."""
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from Frontier import granary
from Frontier.certificates import interest_for
from Frontier.clock import DAY
from Frontier.models import BERRY, COIN, CRYSTAL, TIMBER, Account, Certificate, Event, Loan, Resident, Voyage, VoyageCrew
from Frontier.testing import SATS, TownCase
from Frontier.turn import plain, take_turn
from Frontier.voyages import outcome


def secret_for(voyage, wanted):
    """A secret with which a ship that sails now has this result. wanted: None or the number of a find."""
    for number in range(10_000):
        secret = f'{number:064x}'
        if outcome(secret, voyage.word, voyage.danger) == wanted:
            return secret


class LoansFirstCase(TownCase):
    """As in test_lodge.LodgeTests: made-up prices, and the books are checked after every test."""
    CHOSEN = {'loan_days': 0}  # a loan never gets late while the tests wait for certificates
    is_real = False

    def setUp(self):
        super().setUp()
        self.prices = {BERRY: Fraction(2, 100), TIMBER: Fraction(5, 100), CRYSTAL: Fraction(25, 100)}
        for name in ('safe_price', 'held_price'):
            patcher = patch(f'Frontier.watch.{name}', lambda land, good: self.prices[good])
            patcher.start()
            self.addCleanup(patcher.stop)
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

    def loan(self, settler=None):
        return self.see(settler or self.ann)['lodge']['loans'][0]

    def on_quib(self, settler=None, amount=50):
        """A loan of 50 coins on a common quib. Nothing is owed on it but that until time passes."""
        settler = settler or self.ann
        quib = self.quib(settler, rarity=0)
        return quib, self.do(settler, 'borrow', amount=amount, resident=quib.pk)['result']['loan']

    def repaid_by_itself(self, settler):
        return Event.objects.filter(land=self.land, kind='repay', settler=settler).exists()


class BoardTests(LoansFirstCase):
    """What a seller gets pays their loans first."""

    def test_coins_for_goods_pay_the_loan_and_only_the_rest_reaches_the_purse(self):
        _quib, loan = self.on_quib()
        before = self.has(self.ann)
        number = self.do(self.ann, 'board_offer', what='berry', amount='100', price='80')['result']['offer']
        self.do(self.bob, 'board_buy', offer=number)
        self.assertEqual((self.has(self.ann) - before, self.has(self.bob), self.has(self.bob, BERRY)), (30 * SATS, 9_920 * SATS, 100 * SATS))
        self.assertEqual(Loan.objects.get(pk=loan).status, 'paid')
        self.assertTrue(self.repaid_by_itself(self.ann))

    def test_coins_for_a_certificate_pay_the_loan(self):
        number = self.do(self.ann, 'fix_savings', amount='100', days=30)['result']['certificate']
        self.on_quib()
        before = self.has(self.ann)
        offer = self.do(self.ann, 'board_offer', what='certificate', certificate=number, price='40')['result']['offer']
        self.do(self.bob, 'board_buy', offer=offer)
        self.assertEqual(Certificate.objects.get(pk=number).holder, self.bob)
        self.assertEqual((self.has(self.ann), self.loan()['owed'], self.has(self.bob)), (before, '10', 9_960 * SATS))

    def test_a_buyer_with_a_loan_pays_nothing_back_by_buying(self):
        self.on_quib(self.bob)
        number = self.do(self.ann, 'board_offer', what='berry', amount='100', price='80')['result']['offer']
        self.do(self.bob, 'board_buy', offer=number)
        self.assertEqual((self.loan(self.bob)['owed'], self.has(self.ann)), ('50', 1_080 * SATS))


class VoyageTests(LoansFirstCase):
    def ship(self, settler, route='near', **data):
        return Voyage.objects.get(pk=self.do(settler, 'voyage_open', route=route, **data)['result']['voyage'])

    def fill_wrecks(self, coins):
        with take_turn(self.land) as turn:
            turn.move('chest', 'wrecks', COIN, coins * SATS)
            turn.note('test')

    def end(self, ship, wanted):
        """Let a ship that sailed come home with this result."""
        ship.refresh_from_db()
        ship.secret = secret_for(ship, wanted)
        ship.save(update_fields=['secret'])
        self.wait(ship.due - self.time)
        ship.refresh_from_db()
        return ship

    def test_coins_in_a_treasure_pay_the_loan_and_the_stake_comes_back(self):
        self.on_quib()
        sailor = self.quib(self.ann, power=10_000)
        self.fill_wrecks(100)
        before = self.has(self.ann)
        ship = self.ship(self.ann, coins='50', residents=[sailor.pk])
        self.assertEqual(self.has(self.ann), before - 50 * SATS)
        ship = self.end(ship, 2)
        self.assertEqual(ship.status, Voyage.BACK)
        got = VoyageCrew.objects.get(voyage=ship, settler=self.ann).got[COIN]
        self.assertGreater(got, 0)
        self.assertLess(got, 50 * SATS)
        # The 50 coins that they brought come back; all coins of the treasure went to the loan.
        self.assertEqual(self.has(self.ann), before)
        self.assertAlmostEqual(float(self.loan()['owed']), 50 - got / SATS, delta=0.1)
        self.assertTrue(self.repaid_by_itself(self.ann))


class CertificateTests(LoansFirstCase):
    """Fixed savings pay whoever holds the certificate at the end. The interest is earned; the saved coins are not."""

    def test_the_interest_pays_the_loan_and_the_saved_coins_reach_the_purse(self):
        number = self.do(self.ann, 'fix_savings', amount='500', days=30)['result']['certificate']
        interest = interest_for(500 * SATS, 30, Decimal('4.5'))
        self.on_quib()
        self.wait(30 * DAY)
        before = self.has(self.ann)
        result = self.do(self.ann, 'cash_certificate', certificate=number)['result']
        self.assertEqual(self.has(self.ann) - before, 500 * SATS)
        self.assertEqual((result['interest'], result['to_loans']), (plain(interest), plain(interest)))
        self.assertTrue(self.repaid_by_itself(self.ann))

    def test_whoever_holds_it_at_the_end_pays_their_loan_with_the_interest(self):
        number = self.do(self.ann, 'fix_savings', amount='500', days=30)['result']['certificate']
        interest = interest_for(500 * SATS, 30, Decimal('4.5'))
        self.do(self.ann, 'give', player=self.bob.pk, what='certificate', certificate=number)
        self.on_quib(self.bob)
        self.wait(30 * DAY)
        before = self.has(self.bob)
        result = self.do(self.bob, 'cash_certificate', certificate=number)['result']
        self.assertEqual((self.has(self.bob) - before, result['to_loans']), (500 * SATS, plain(interest)))
        self.assertFalse(self.repaid_by_itself(self.ann))


class OwnCoinsTests(LoansFirstCase):
    """A player's own deposit or saved coins coming back pay nothing back."""

    def test_a_certificate_cashed_early(self):
        number = self.do(self.ann, 'fix_savings', amount='500', days=30)['result']['certificate']
        self.on_quib()
        before = self.has(self.ann)
        result = self.do(self.ann, 'cash_certificate', certificate=number, early=True)['result']
        self.assertEqual((self.has(self.ann) - before, self.loan()['owed']), (500 * SATS, '50'))
        self.assertNotIn('to_loans', result)
        self.assertFalse(self.repaid_by_itself(self.ann))

    def test_savings_taken_out_of_the_granary(self):
        self.do(self.ann, 'save', amount='200')
        self.on_quib()
        before = self.has(self.ann)
        result = self.do(self.ann, 'take_savings', all=True)['result']
        self.assertGreater(self.has(self.ann) - before, 199 * SATS)
        self.assertEqual(self.has(self.ann) - before, int(Decimal(result['taken']) * SATS))
        self.assertEqual(self.loan()['owed'], '50')
        self.assertNotIn('to_loans', result)
        self.assertFalse(self.repaid_by_itself(self.ann))

    def test_coins_back_from_a_ship_that_did_not_sail(self):
        self.on_quib()
        before = self.has(self.ann)
        ship = self.do(self.ann, 'voyage_open', route='near', coins='25')['result']['voyage']
        self.assertEqual(Voyage.objects.get(pk=ship).status, Voyage.GATHERING)
        self.assertEqual(self.has(self.ann), before - 25 * SATS)
        result = self.do(self.ann, 'voyage_leave', voyage=ship)['result']
        self.assertEqual((self.has(self.ann), self.loan()['owed']), (before, '50'))
        self.assertNotIn('to_loans', result)
        self.assertFalse(self.repaid_by_itself(self.ann))
