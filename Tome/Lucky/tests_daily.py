"""The daily wheel: who can spin, what it pays, where that comes from, and its pages."""
import copy
import json
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import count
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.core.cache import cache
from django.template import Context, Template
from django.urls import reverse
from django.utils import timezone

from Casino.limits import take_break
from Chain.actions import fail_action
from Chain.models import ChainAction
from Chain.chain import EVR, NodeUnavailable, ChainError, to_sats
from Quibloom import draw, game, quibs
from Quibloom.models import Garden, Keeper, Quib, QuibMove
from Quibloom.test_coin import AHEAD
from Chain.chain import Party
from User.testing import confirm_password_recently

from . import bank, daily, daily_pages, play, proof
from .models import DailySpin, DailyWheel, House, QuibClaim, Transfer, WheelDeposit
from .tests_bank import APPLES, CHIP, BankTestCase

STONE = 'PRACTICE#STONE'


class DailyCase(BankTestCase):
    def setUp(self):
        super().setUp()
        for target, stand_in in {'Chain.page.refresh_actions': lambda user: None, 'Lucky.daily_pages.refresh_actions': lambda user: None}.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        cache.clear()
        self.made_in = Garden.objects.create(
            title='Old meadow', status=Garden.STATUS_PAUSED, options={}, coin='LIGHT', coin_name='Light', units=0, pot=self.address('old-pot'),
            created_by=self.staff, open_action=ChainAction.objects.create(user=self.staff, kind='test', summary='test', status=ChainAction.STATUS_CONFIRMED))
        for user in (self.anna, self.ben):
            self.trust(user)
        self.house = self.open_house()
        self.units[CHIP] = self.units[STONE] = 0
        self.supply[STONE] = 1
        self.ledger['staff', STONE] = to_sats(1)
        self.wheel = daily.wheel_of(self.house)

    def trust(self, user):
        User.objects.filter(pk=user.pk).update(date_joined=timezone.now() - timedelta(days=2))
        WheelDeposit.objects.create(user=user)
        self.make_quib(user)
        user.refresh_from_db()

    def make_quib(self, user, status=ChainAction.STATUS_CONFIRMED):
        """Someone once paid for a quib, which is gone since."""
        keeper = Keeper.objects.create(garden=self.made_in, user=user)
        quib = Quib.objects.create(garden=self.made_in, keeper=keeper, secret='s', commitment='c', status=Quib.STATUS_BURNED)
        return QuibMove.objects.create(quib=quib, keeper=keeper, kind=QuibMove.KIND_MAKE, action=ChainAction.objects.create(
            user=user, kind='test', summary='test', txid=f'made{user.pk}', status=status))

    def places(self, *places, chips_a_day=1000, **values):
        """A wheel with chips, or nothing for 0, as (amount, weight)."""
        self.wheel.places = []
        for amount, weight in places:
            self.wheel.places.append(daily._place(self.wheel.places, CHIP if amount else '', 'Chip' if amount else '', to_sats(amount), weight))
        self.wheel.chips_a_day_sats, self.wheel.is_open = to_sats(chips_a_day), True
        for key, value in values.items():
            setattr(self.wheel, key, value)
        self.wheel.save()

    def now(self):
        self.wheel.refresh_from_db()
        self.house.refresh_from_db()
        return self.wheel

    def closed(self):
        self.now()
        return daily.why_closed(self.house, self.wheel, daily.today())

    def turn(self, user=None, stop=None, day=0):
        """Spin, days from now, and stop at a place where one is given."""
        def spin():
            return daily.spin(self.house, user or self.anna, 'a word', daily.fingerprint(daily.shown(self.now())))
        with patch('Lucky.daily.today', return_value=int(timezone.now().timestamp()) // daily.DAY + day):
            if stop is None:
                return spin()
            with patch('Lucky.daily.wheel_place', return_value=stop):
                return spin()

    def lucky_secret(self, wanted, day=None):
        """Give anna a book whose secret really stops the wheel at a place, so that the proof holds too."""
        weights = [one['weight'] for one in daily.shown(self.now())]
        for number in range(5000):
            if proof.wheel_place(f'{number:064x}', 'a word', day or daily.today(), weights) == wanted:
                self.seat(self.house).books.filter(revealed_at=None).delete()
                with patch('Lucky.play.new_secret', return_value=f'{number:064x}'):
                    return play.open_book(self.seat(self.house))
        self.fail('No secret found.')

    def add_apples(self, amount='5', pool='50', weight='10'):
        action = daily.add_prize(self.staff, self.house, APPLES, amount, weight, pool)
        self.now()
        return action


class SpinTests(DailyCase):
    def test_the_first_wheel_is_closed_and_has_chips(self):
        self.assertFalse(self.wheel.is_open)
        self.assertEqual(sum(one['weight'] for one in self.wheel.places), 1000)
        self.assertEqual(self.wheel.chips_a_day_sats, to_sats(bank.SUPPLY) // 10_000)
        self.assertEqual(daily.costs(self.house, self.wheel)['average'], Decimal('7.44'))

    def test_chips_come_from_the_bank(self):
        self.places((0, 1), (50, 1))
        before = self.house.bank_sats
        one = self.turn(stop=1)
        self.assertEqual((one.coin, one.amount_sats, one.place), (CHIP, to_sats(50), 1))
        self.now()
        self.assertEqual((self.seat(self.house).balance_sats, self.house.bank_sats), (to_sats(50), before - to_sats(50)))
        self.check_books(self.house)

    def test_nothing(self):
        self.places((0, 1), (50, 1))
        self.assertEqual(self.turn(stop=0).coin, '')
        self.assertEqual((self.seat(self.house).balance_sats, self.seat(self.house).entries.count()), (0, 0))

    def test_once_a_day(self):
        self.places((0, 1), (50, 1))
        one = self.turn()
        with self.assertRaisesMessage(play.LuckyError, 'You had your spin for today'):
            self.turn()
        with self.assertRaises(IntegrityError), transaction.atomic():
            DailySpin.objects.create(wheel=self.wheel, seat=one.seat, book=one.book, day=one.day, places=[], place=0)
        self.turn(self.ben)
        self.turn(day=1)
        self.assertEqual(DailySpin.objects.count(), 3)
        self.check_books(self.house)

    def test_a_wheel_that_changed_takes_no_spin(self):
        self.places((0, 1), (50, 1))
        seen = daily.fingerprint(daily.shown(self.wheel))
        daily.change_prize(self.house, 2, '40', '1')
        with self.assertRaisesMessage(play.LuckyError, 'have just changed'):
            daily.spin(self.house, self.anna, 'a word', seen)
        self.assertFalse(DailySpin.objects.exists())

    def test_needs_a_word(self):
        self.places((0, 1), (50, 1))
        with self.assertRaisesMessage(play.LuckyError, 'Add a word'):
            daily.spin(self.house, self.anna, ' ', daily.fingerprint(daily.shown(self.wheel)))

    def test_it_comes_out_as_likely_as_it_says(self):
        weights = [1, 3, 6]
        stops = [proof.wheel_place('00' * 32, 'a word', day, weights) for day in range(6000)]
        for place, weight in enumerate(weights):
            self.assertAlmostEqual(stops.count(place) / 6000, weight / 10, delta=0.025)

    def test_the_proof_adds_up_and_finds_changes(self):
        self.places((0, 1), (50, 1))
        self.lucky_secret(1)
        self.turn()
        self.spin(self.house, 10)
        document = bank.cash_out(self.house, self.anna, 5).proof
        is_right, findings = proof.check_proof(document)
        self.assertTrue(is_right, findings)
        self.assertIn('Daily wheel', [label for label, *_rest in findings])
        for change in (
            lambda entry: entry.update(amount='60'), lambda entry: entry.update(place=0), lambda entry: entry.update(commitment='00'),
            lambda entry: entry['wheel'].__setitem__(1, [CHIP, '60', 1]), lambda entry: entry.pop('wheel'),
        ):
            fake = copy.deepcopy(document)
            change(fake['other'][0])
            self.assertFalse(proof.check_proof(fake)[0])
        # Twice on one day.
        fake = copy.deepcopy(document)
        fake['other'].append(fake['other'][0])
        self.assertIn(('Daily wheel', False), [(label, ok) for label, _detail, ok in proof.check_proof(fake)[1]])
        self.confirm()
        self.check_books(self.house)

    def test_a_book_with_only_a_spin_is_kept_and_checked(self):
        self.places((0, 1), (50, 1))
        one = self.turn()
        self.assertIsNone(daily.is_right(one))
        play.reveal(self.house, self.seat(self.house))
        one = DailySpin.objects.select_related('book').get(pk=one.pk)
        self.assertTrue(daily.is_right(one))
        one.place = 1 - one.place
        self.assertFalse(daily.is_right(one))
        # Buying chips clears a seat that ran empty. The spin stays.
        self.give(self.house, 10)
        self.assertTrue(DailySpin.objects.filter(pk=one.pk).exists())
        self.check_books(self.house)


class WhoTests(DailyCase):
    def setUp(self):
        super().setUp()
        self.places((0, 1), (50, 1))

    def refused(self, text):
        self.assertIn(text, daily.why_not_you(self.house, self.anna)['text'])
        with self.assertRaisesMessage(play.LuckyError, text):
            self.turn()

    def test_new_accounts_wait(self):
        User.objects.filter(pk=self.anna.pk).update(date_joined=timezone.now() - timedelta(hours=23))
        self.anna.refresh_from_db()
        self.refused('once it is 1 day old')

    def test_no_email_is_needed(self):
        User.objects.filter(pk=self.anna.pk).update(email='')
        self.turn()

    def test_evr_has_to_have_come_in_from_outside(self):
        WheelDeposit.objects.filter(user=self.anna).delete()
        with patch('Lucky.deposits.from_outside', return_value=Decimal('99.99999999')) as look:
            self.refused('So far it received 99.99999999 test EVR')
            # Asked once a minute at most.
            self.assertEqual(look.call_count, 1)
        cache.clear()
        with patch('Lucky.deposits.from_outside', return_value=Decimal(100)):
            self.turn()
        # From then on nobody asks the node.
        with patch('Lucky.deposits.from_outside', side_effect=AssertionError):
            self.turn(day=1)

    def test_what_counts_as_a_deposit(self):
        """The node is a list of payments to anna: (txid, EVR, who paid)."""
        WheelDeposit.objects.filter(user=self.anna).delete()
        self.address('casino-vault')
        payments = [('gift', 500, 'casino-vault'), ('change', 500, 'anna'), ('a', 60, 'stranger')]

        def node(method, *args):
            if method == 'getaddressdeltas':
                return [{'txid': txid, 'satoshis': to_sats(evr), 'assetName': 'EVR'} for txid, evr, _who in payments] + [
                    {'txid': 'spent', 'satoshis': -to_sats(60), 'assetName': 'EVR'}]
            return {'vin': [{'address': next(who for txid, _evr, who in payments if txid == args[0])}]}
        with patch('Welcome.recovery_words.call', node), patch('Welcome.recovery_words.user_addresses', lambda user: ['anna']), \
                patch('Welcome.recovery_words._is_ours', lambda senders: bool(senders & {'casino-vault', 'anna'})):
            self.refused('So far it received 60 test EVR')
            payments.append(('b', 40, 'stranger'))
            cache.clear()
            self.turn()

    def test_a_node_that_does_not_answer(self):
        WheelDeposit.objects.filter(user=self.anna).delete()
        with patch('Lucky.deposits.from_outside', side_effect=NodeUnavailable('off')):
            self.refused('can\'t check right now')
        with patch('Lucky.deposits.from_outside', return_value=Decimal(100)):
            self.turn()

    def test_test_evr_and_test_quibs_do_not_count_for_real(self):
        House.objects.update(network_mode='mainnet')
        self.house.refresh_from_db()
        with patch('Lucky.deposits.from_outside', return_value=Decimal(3)):
            self.assertIn('So far it received 3 EVR', daily.why_not_you(self.house, self.anna)['text'])
        WheelDeposit.objects.create(user=self.anna, network_mode='mainnet')
        self.assertIn('first quib', daily.why_not_you(self.house, self.anna)['text'])

    def test_a_quib_has_to_have_been_made(self):
        for status in (ChainAction.STATUS_SENT, ChainAction.STATUS_FAILED):
            ChainAction.objects.filter(user=self.anna, kind='test').update(status=status)
            self.refused('Make your first quib')
        ChainAction.objects.filter(user=self.anna, kind='test').update(status=ChainAction.STATUS_CONFIRMED)
        # Bringing in one that somebody else made is not enough.
        QuibMove.objects.filter(action__user=self.anna).update(kind=QuibMove.KIND_BRING_IN)
        self.refused('no open Quibloom game')
        Garden.objects.update(status=Garden.STATUS_OPEN)
        self.assertEqual(daily.why_not_you(self.house, self.anna)['url'], reverse('quibloom', args=[self.made_in.pk]))

    def test_a_break_counts_here_too(self):
        take_break(self.anna, 'day')
        self.refused('taking a break')

    def test_an_end_to_the_spins_of_a_day(self):
        self.places((0, 1), (50, 1), spins_a_day=1)
        self.turn(self.ben)
        self.assertIn('All 1 spins', self.closed())
        with self.assertRaisesMessage(play.LuckyError, 'used up'):
            self.turn()
        self.turn(day=1)


class ClosingTests(DailyCase):
    def test_the_chips_of_a_day(self):
        self.places((10, 1), (60, 1), chips_a_day=100)
        self.turn(stop=1)
        self.assertIn('gave away most of today', self.closed())
        with self.assertRaisesMessage(play.LuckyError, 'opens again after 00:00 UTC'):
            self.turn(self.ben)
        self.turn(self.ben, day=1)

    def test_never_what_others_play_for(self):
        self.places((0, 1), (50, 1))
        House.objects.update(bank_sats=to_sats(1000))
        with patch('Lucky.play.at_risk', return_value=to_sats(960)):
            self.assertIn('bank is too low', self.closed())
            with self.assertRaisesMessage(play.LuckyError, 'bank is too low'):
                self.turn()
        self.assertEqual(self.closed(), '')

    def test_paused_or_closed(self):
        self.places((0, 1), (50, 1))
        daily.set_open(self.house, False)
        self.assertIn('closed right now', self.closed())
        daily.set_open(self.house, True)
        bank.set_paused(self.house, True)
        self.assertIn('casino is closed', self.closed())

    def test_it_needs_a_prize_to_open(self):
        self.places((0, 1), is_open=False)
        with self.assertRaisesMessage(ChainError, 'at least 2 places'):
            daily.set_open(self.house, True)


class PoolTests(DailyCase):
    def setUp(self):
        super().setUp()
        self.places((0, 50), (10, 40))

    def test_another_coin(self):
        self.add_apples('5', '9')
        # Until it is in a block, players don't see it.
        self.assertEqual((len(daily.shown(self.wheel)), len(self.wheel.places), self.closed()), (2, 3, ''))
        self.confirm()
        self.assertEqual(len(daily.shown(self.now())), 3)
        self.check_books(self.house)
        self.turn(stop=2)
        purse = self.seat(self.house).purses.get(coin=APPLES)
        self.assertEqual(purse.balance_sats, to_sats(5))
        self.assertIn('ran low on APPLES', self.closed())
        self.check_books(self.house)
        daily.fill(self.staff, self.house, self.wheel.pools.get(), '1')
        self.assertIn('ran low', self.closed())
        self.confirm()
        self.confirm()
        self.assertEqual((self.closed(), self.wheel.pools.get().pool_sats), ('', to_sats(5)))
        self.check_books(self.house)

    def test_a_coin_goes_to_the_wallet_with_its_proof(self):
        self.add_apples()
        self.confirm()
        self.lucky_secret(2)
        self.turn()
        transfer = bank.cash_out(self.house, self.anna, coin=APPLES)
        self.confirm()
        self.assertTrue(proof.check_proof(transfer.proof)[0])
        self.assertEqual(self.ledger['anna', APPLES], to_sats(5))
        self.check_books(self.house)

    def test_a_collectible_leaves_with_its_winner(self):
        daily.add_prize(self.staff, self.house, STONE, '', '10')
        self.confirm()
        self.assertEqual(daily.odds(daily.shown(self.now()))[2][1], Fraction(1, 10))
        with self.assertRaisesMessage(ChainError, 'only one'):
            daily.add_prize(self.staff, self.house, STONE, '', '10')
        self.lucky_secret(2)
        one = self.turn()
        self.assertEqual((one.coin, daily.prize_words(one.places[one.place])), (STONE, STONE))
        self.assertEqual(daily.odds(daily.shown(self.now()))[0][1], Fraction(5, 9))
        self.assertEqual(self.closed(), '')
        self.check_books(self.house)
        bank.cash_out(self.house, self.anna, coin=STONE)
        self.confirm()
        self.assertEqual(self.ledger['anna', STONE], to_sats(1))
        self.check_books(self.house)
        # Somebody else can put it on again later.
        self.ledger['ben', STONE], self.ledger['anna', STONE] = to_sats(1), 0
        daily.add_prize(self.ben, self.house, STONE, '', '10')
        self.confirm()
        self.assertEqual((len(daily.shown(self.now())), self.wheel.pools.get().owner), (3, self.ben))

    def test_never_evr_or_what_is_not_there(self):
        for coin, text in ((EVR, 'never EVR'), ('PRACTICE!', 'can\'t be a prize'), ('$GOLD', 'can\'t be a prize'), ('NO_SUCH', 'does not exist')):
            with self.subTest(coin), self.assertRaisesMessage(ChainError, text):
                daily.add_prize(self.staff, self.house, coin, '1', '10', '10')
        with self.assertRaisesMessage(ChainError, 'you have'):
            self.add_apples('5', '5000')
        with self.assertRaisesMessage(ChainError, 'at least as much as one prize'):
            self.add_apples('5', '4')
        self.assertEqual(len(self.now().places), 2)

    def test_a_filling_that_never_happened(self):
        action = self.add_apples()
        fail_action(action, 'no')
        self.assertEqual((len(self.now().places), self.wheel.pools.get().pool_sats), (2, 0))

    def test_what_is_left_goes_back(self):
        self.add_apples()
        self.confirm()
        daily.add_prize(self.staff, self.house, APPLES, '2', '5')
        before = self.ledger['staff', APPLES]
        pool = daily.remove_prize(self.house, 3)
        self.assertIsNone(daily.return_rest(self.house, pool))
        daily.remove_prize(self.house, 4)
        action = daily.return_rest(self.house, pool)
        self.assertEqual((self.ledger['staff', APPLES], self.wheel.pools.get().pool_sats), (before + to_sats(50), 0))
        self.check_books(self.house)
        fail_action(action, 'no')
        self.ledger['staff', APPLES] -= to_sats(50)
        self.ledger['casino-pot1', APPLES] += to_sats(50)
        self.check_books(self.house)
        self.assertEqual([problem for _pool, problem in daily.run()], [''])
        self.assertEqual((self.ledger['staff', APPLES], list(daily.run())), (before + to_sats(50), []))

    def test_taken_off_while_it_is_on_its_way(self):
        self.add_apples()
        daily.remove_prize(self.house, 3)
        self.assertEqual(list(daily.run()), [])
        self.confirm()
        self.check_books(self.house)
        self.assertEqual([problem for _pool, problem in daily.run()], [''])
        self.assertEqual(self.ledger['staff', APPLES], to_sats(1000))

    def test_only_who_filled_it_adds_more(self):
        self.add_apples()
        self.confirm()
        self.ledger['ben', APPLES] = to_sats(10)
        with self.assertRaisesMessage(ChainError, 'only they can add'):
            daily.fill(self.ben, self.house, self.wheel.pools.get(), '5')

    def test_limits(self):
        for chips, spins, text in ((5, 200, 'biggest prize'), (10 ** 8, 200, 'at most 1% of the bank'), (100, 0, 'whole number'), (100, 'x', 'whole number')):
            with self.subTest(text), self.assertRaisesMessage(ChainError, text):
                daily.set_limits(self.house, chips, spins, 3)
        daily.set_limits(self.house, 100, 20, 3)
        self.assertEqual((self.now().chips_a_day_sats, self.wheel.spins_a_day), (to_sats(100), 20))
        with self.assertRaisesMessage(ChainError, 'at most 100 Chip a day'):
            daily.add_prize(self.staff, self.house, CHIP, '101', '1')
        with self.assertRaisesMessage(ChainError, 'whole number'):
            daily.add_prize(self.staff, self.house, CHIP, '10', '0')
        for _more in range(daily.MOST_PLACES - 2):
            daily.add_without_coin(self.house, '1')
        with self.assertRaisesMessage(ChainError, 'at most 12 places'):
            daily.add_without_coin(self.house, '1')


class QuibTests(DailyCase):
    def setUp(self):
        super().setUp()
        vaults = count(1)
        for target, stand_in in {
            'Quibloom.quibs.spendable_outputs': self.outputs, 'Quibloom.quibs.balance': self.held,
            'Quibloom.quibs.holds': lambda addresses, asset: any(self.held(address, asset) for address in addresses),
            'Quibloom.quibs.user_party': lambda user: Party({user.username: 'key'}, user.username),
            'Quibloom.quibs.user_addresses': lambda user: [user.username],
            'Quibloom.quibs.call': self.quib_node, 'Quibloom.quibs.store_asset_metadata': self.keep,
            'Quibloom.quibs.KuboAPIUploader.upload_bytes': lambda _self, content, **options: SimpleNamespace(cid='picture'),
            'Quibloom.quibs.new_vault': lambda: self.address(f'vault{next(vaults)}'),
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.garden = self.create()
        House.objects.update(garden=self.garden)
        self.house = House.objects.get(pk=self.house.pk)
        self.ledger['anna', EVR] = self.ledger['ben', EVR] = to_sats(50)
        self.places((0, 50), (10, 50), quibs_a_day=3)
        for level in range(5):
            daily.add_without_coin(self.house, '10', level)

    def quib_node(self, method, *args):
        if method == 'getblockcount':
            return 100
        if method == 'getblockhash':
            return 'a' * 64
        return self.call(method, *args)

    def keep(self, document):
        self.record = document
        return 'metadata'

    def now(self):
        # Without what this object remembers of its casino and game.
        self.wheel = DailyWheel.objects.get(pk=self.wheel.pk)
        self.house.refresh_from_db()
        return self.wheel

    def turn(self, user=None, stop=None, day=0):
        user = user or self.anna
        with patch('Lucky.daily.today', return_value=int(timezone.now().timestamp()) // daily.DAY + day), patch('Lucky.daily.wheel_place', return_value=stop):
            return daily.spin(self.house, user, 'a word', daily.fingerprint(daily.shown(self.now(), user)))

    def levels(self, user=None):
        return [one['level'] for one in daily.shown(self.now(), user) if one['level'] is not None]

    def win(self, level=3, user=None, day=0):
        return self.turn(user, 2 + level, day).claim

    def collect(self, claim, user=None):
        quib = daily.prepare(self.house, user or self.anna, claim)
        return quib, quibs.adopt(claim.garden, user or self.anna, 'moss')

    def is_open(self, claim):
        return daily.open_claims(claim.user).filter(pk=claim.pk).exists()

    def test_a_quib_that_was_won(self):
        for level in (0, 4):
            user = {0: self.anna, 4: self.ben}[level]
            claim = self.win(level, user)
            self.assertEqual((claim.garden, claim.level, claim.spin.coin, self.is_open(claim)), (self.garden, level, '', True))
            before = self.ledger[user.username, EVR]
            _quib, made = self.collect(claim, user)
            self.assertEqual((made.status, made.rarity, made.won_level, self.is_open(claim)), ('playing', level, level, False))
            # Its player paid for the making, as for any other.
            self.assertGreater(before - self.ledger[user.username, EVR], to_sats(5))
            record = self.record['quibloom']
            self.assertEqual(record['chances'], [100 if one == level else 0 for one in range(5)])
            is_right, findings = draw.check_draw(record, made.asset)
            self.assertTrue(is_right, findings)
            with self.assertRaisesMessage(ChainError, 'already collected'):
                daily.prepare(self.house, user, claim)
        self.check_books(self.house)

    def test_what_is_on_offer_makes_room_once(self):
        ordinary = quibs.offer(self.garden, self.anna)
        claim = self.win()
        quib = daily.prepare(self.house, self.anna, claim)
        self.assertFalse(Quib.objects.filter(pk=ordinary.pk).exists())
        self.assertEqual((daily.prepare(self.house, self.anna, claim), quibs.offer(self.garden, self.anna), Quib.objects.exclude(garden=self.made_in).count()), (quib, quib, 1))

    def test_a_payment_that_fails_keeps_the_claim(self):
        claim = self.win()
        daily.prepare(self.house, self.anna, claim)
        self.answers += [AHEAD] * quibs.TRIES
        with self.assertRaises(ChainError):
            quibs.adopt(self.garden, self.anna, 'moss')
        self.assertTrue(self.is_open(claim))
        quib = Quib.objects.exclude(garden=self.made_in).get()
        # Trying again gives the same draw, not another one.
        _quib, made = self.collect(claim)
        self.assertEqual((made, made.traits, self.is_open(claim)), (quib, quib.traits, False))
        fail_action(made.moves.last().action, 'no')
        self.assertTrue(self.is_open(claim))
        QuibClaim.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        daily.tidy_claims()
        self.assertTrue(self.is_open(claim))

    def test_only_who_won_it_and_only_there(self):
        claim = self.win()
        with self.assertRaises(QuibClaim.DoesNotExist):
            daily.prepare(self.house, self.ben, claim)
        other = self.create(title='Other', coin_choice='existing', coin=APPLES, deposit='100')
        self.assertIsNone(quibs.offer(other, self.anna).won_level)
        self.assertIsNone(quibs.offer(self.garden, self.ben).won_level)

    def test_one_quib_at_a_time(self):
        quibs.adopt(self.garden, self.anna, 'moss')
        self.confirm()
        claim = self.win()
        with self.assertRaisesMessage(ChainError, 'Take yours out'):
            daily.prepare(self.house, self.anna, claim)
        with transaction.atomic():
            game.stop_quib(game.locked_keeper(self.garden, self.anna))
            Quib.objects.update(status=Quib.STATUS_OUT)
        self.assertEqual(self.collect(claim)[1].rarity, 3)

    def test_it_runs_out(self):
        claim = self.win()
        daily.prepare(self.house, self.anna, claim)
        QuibClaim.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaisesMessage(ChainError, 'time is over'):
            daily.prepare(self.house, self.anna, claim)
        self.assertEqual(list(daily.run()), [])
        self.assertIsNone(quibs.offer(self.garden, self.anna).won_level)
        self.assertEqual(len(self.levels(self.anna)), 5)

    def test_time_waits_while_the_game_is_closed(self):
        claim = self.win()
        QuibClaim.objects.update(expires_at=timezone.now() + timedelta(days=1))
        Garden.objects.update(status=Garden.STATUS_PAUSED)
        daily.tidy_claims()
        claim.refresh_from_db()
        self.assertGreater(claim.expires_at, timezone.now() + timedelta(days=6))
        self.assertEqual(self.levels(), [])

    def test_when_there_are_none_to_win_the_odds_say_so(self):
        self.assertEqual(self.levels(self.anna), [0, 1, 2, 3, 4])
        self.assertEqual(daily.odds(daily.shown(self.now()))[0][1], Fraction(1, 3))
        self.win(0)
        # One at a time for each player, whatever the day.
        self.assertEqual((self.levels(self.anna), len(self.levels(self.ben))), ([], 5))
        self.assertEqual(daily.odds(daily.shown(self.now(), self.anna))[0][1], Fraction(1, 2))
        DailyWheel.objects.update(quibs_a_day=1)
        self.assertEqual(self.levels(self.ben), [])
        self.assertIn('All quibs of today', daily.why_no_quibs(self.now(), self.ben))
        self.turn(self.ben, 1)
        self.win(1, self.ben, day=1)
        House.objects.update(garden=None)
        self.assertIn('no open Quibloom game', daily.why_no_quibs(self.now()))
        daily.set_limits(self.house, 1000, 200, 3, self.garden)
        self.assertEqual(daily.garden_of(self.now()), self.garden)

    def test_pages(self):
        self.client.force_login(self.anna)
        url = reverse('lucky_daily', args=[self.house.pk])
        self.assertContains(self.client.get(url), 'you win the level, not the making')
        claim = self.win(2)
        page = self.client.get(url)
        self.assertContains(page, 'You won a quib: Rare quib')
        self.assertContains(page, '20% of them are at least this rare')
        self.assertContains(page, 'You still have a quib to collect')
        answer = self.client.post(reverse('lucky_daily_collect', args=[self.house.pk]), {'claim': claim.pk})
        self.assertRedirects(answer, reverse('quibloom_new', args=[self.garden.pk]), fetch_redirect_response=False)
        with patch('Quibloom.quibs.movable', return_value=[]):
            page = self.client.get(answer.url)
        self.assertContains(page, 'You won the level of this one')
        self.assertEqual([one['chance'] for one in page.context['levels']], [0, 0, 100, 0, 0])
        self.client.force_login(self.ben)
        self.assertEqual(self.client.post(reverse('lucky_daily_collect', args=[self.house.pk]), {'claim': claim.pk}).status_code, 404)


class PictureTests(DailyCase):
    def test_places_are_as_wide_as_they_are_likely(self):
        self.places((0, 70), (10, 29), (50, 1))
        wide = {}
        for piece in daily_pages.drawing(self.wheel.places):
            wide[piece['place']] = wide.get(piece['place'], 0) + float(piece['end']) - float(piece['start'])
        for place, weight in enumerate((70, 29, 1)):
            self.assertAlmostEqual(wide[place], weight * 3.6, places=2)
        self.assertEqual(len(daily_pages.drawing(self.wheel.places[:1])), 1)
        self.assertEqual(daily_pages.drawing([]), [])

    def test_chances_in_words(self):
        for chance, words in (((1, 4), '25%, 1 in 4'), ((1, 3), '33.3%, 1 in 3'), ((2, 5), '40%, 2 in 5'), ((3, 11), '27.2%, about 1 in 4'), ((3, 5), '60%'), ((1, 3000), '0.0333%, 1 in 3,000')):
            self.assertEqual(daily.chance_words(Fraction(*chance)), words)


class PageTests(DailyCase):
    def setUp(self):
        super().setUp()
        self.places((0, 60), (50, 40))
        self.url = reverse('lucky_daily', args=[self.house.pk])

    def post(self, **data):
        return self.client.post(reverse('lucky_daily_spin', args=[self.house.pk]), json.dumps(data), content_type='application/json')

    def test_a_day_at_the_wheel(self):
        self.client.force_login(self.anna)
        page = self.client.get(self.url)
        self.assertContains(page, 'Spin the wheel</button>')
        self.assertContains(page, '<span>40%</span><span>2 in 5</span>')
        self.assertContains(page, self.seat(self.house).books.get().commitment)
        seen = page.context['seen']
        answer = self.post(word='misty-moon', seen=seen).json()
        self.assertTrue(answer['ok'], answer)
        self.assertIn('Come back after 00:00 UTC', answer['html'])
        again = self.post(word='misty-moon', seen=seen).json()
        self.assertEqual((again['ok'], DailySpin.objects.count()), (False, 1))
        page = self.client.get(self.url)
        self.assertNotContains(page, 'Spin the wheel</button>')
        self.assertContains(page, 'That was your spin for today')
        secret = self.seat(self.house).books.get().secret
        self.assertNotContains(page, secret)
        page = self.client.post(reverse('lucky_daily_reveal', args=[self.house.pk]), follow=True)
        self.assertContains(page, secret)
        self.assertContains(page, 'came out the same')
        DailySpin.objects.update(amount_sats=7)
        self.assertContains(self.client.get(self.url), 'comes out differently')

    def test_visitors_and_reasons(self):
        self.assertContains(self.client.get(self.url), 'Sign in to spin the wheel')
        self.assertFalse(self.house.seats.exists())
        self.assertEqual(self.post().status_code, 401)
        self.client.force_login(self.anna)
        WheelDeposit.objects.all().delete()
        self.enterContext(patch('Lucky.deposits.from_outside', return_value=Decimal(12)))
        page = self.client.get(self.url)
        self.assertContains(page, 'So far it received 12 test EVR')
        self.assertContains(page, reverse('recieve_funds'))
        self.assertIn('So far it received 12', self.post(word='a', seen='').json()['problem'])

    def test_odd_requests(self):
        self.client.force_login(self.anna)
        url = reverse('lucky_daily_spin', args=[self.house.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, '[', content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post(reverse('lucky_daily_reveal', args=[self.house.pk])).status_code, 404)

    def test_the_card_on_the_floor(self):
        def card(user):
            return Template('{% load lucky_daily %}{% daily_wheel house user %}').render(Context({'house': self.house, 'user': user}))
        self.assertIn('Go to the wheel', card(self.anna))
        self.turn(stop=1)
        self.assertIn('You won 50 Chip today', card(self.anna))
        self.assertContains(self.client.get(reverse('lucky_pages', args=[self.house.pk])), 'The daily wheel')
        daily.set_open(self.house, False)
        self.assertEqual(card(self.anna).strip(), '')
        self.assertRedirects(self.client.get(self.url), reverse('lucky', args=[self.house.pk]))

    def test_a_casino_without_a_wheel(self):
        DailyWheel.objects.all().delete()
        self.assertIsNone(daily_pages.standing(self.house, self.anna, ''))
        self.assertEqual(self.client.get(self.url).status_code, 302)


class ManageTests(DailyCase):
    def setUp(self):
        super().setUp()
        self.places((0, 60), (50, 40), is_open=False)
        patcher = patch('Lucky.daily_pages.held', lambda user: ([(APPLES, 1000)], [(STONE, 1)]))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(self.staff)

    def do(self, name, **data):
        return self.client.post(reverse(f'lucky_daily_{name}', args=[self.house.pk]), data, follow=True)

    def test_only_for_admins(self):
        self.client.force_login(self.anna)
        for name in ('add', 'change', 'remove', 'fill', 'limits', 'open'):
            self.assertEqual(self.client.post(reverse(f'lucky_daily_{name}', args=[self.house.pk])).status_code, 302)
        self.assertEqual(self.client.get(reverse('lucky_manage_daily', args=[self.house.pk])).status_code, 302)
        self.assertFalse(self.now().is_open)

    def test_setting_it_up(self):
        page = self.client.get(reverse('lucky_manage_daily', args=[self.house.pk]))
        self.assertContains(page, STONE)
        self.assertContains(self.do('add', coin=CHIP, amount='20', weight='10'), 'The prize is on the wheel')
        self.assertContains(self.do('add', coin='nothing', weight='10'), 'a new place where nothing')
        self.assertContains(self.do('add', coin=APPLES, amount='5', pool='50', weight='10'), 'password')
        self.assertFalse(Transfer.objects.exists())
        confirm_password_recently(self.client)
        self.assertContains(self.do('add', coin=APPLES, amount='5', pool='50', weight='10'), 'on its way')
        self.confirm()
        pool = self.now().pools.get()
        self.assertContains(self.do('fill', pool=pool.pk, amount='3'), 'More APPLES is on its way')
        self.assertContains(self.do('change', place='2', amount='30', weight='5'), 'Changed')
        self.assertContains(self.do('open', open='yes'), 'The daily wheel is open')
        self.assertContains(self.do('limits', chips='500', spins='30', quibs='2'), 'limits are saved')
        self.assertContains(self.do('limits', chips='1', spins='30', quibs='2'), 'biggest prize')
        self.confirm()
        self.assertContains(self.do('remove', place='5'), 'on its way back')
        self.assertContains(self.do('remove', place='99'), 'not on the wheel any more')
        self.assertEqual([one['sats'] // 10 ** 8 for one in self.now().places], [0, 30, 20, 0])
        self.check_books(self.house)


class AbuseTests(DailyCase):
    def test_many_accounts_end_at_the_limits(self):
        """What the wheel can lose in a day, whatever the number of accounts."""
        wheel = self.wheel
        DailyWheel.objects.update(is_open=True, spins_a_day=5, quibs_a_day=0)
        for number in range(7):
            user = User.objects.create_user(f'many{number}')
            self.trust(user)
            try:
                self.turn(user, stop=4)
            except play.LuckyError as exc:
                self.assertIn('used up', str(exc))
        self.assertEqual(wheel.spins.count(), 5)
        self.assertEqual(sum(wheel.spins.values_list('amount_sats', flat=True)), to_sats(500))
        self.check_books(self.house)
