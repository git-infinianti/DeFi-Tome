"""Chips in and out of a casino. The network is the small ledger of Quibloom's tests."""
from datetime import timedelta
from decimal import Decimal
from itertools import cycle
from unittest.mock import patch

from django.db.models import F
from django.utils import timezone

from Casino.limits import set_daily_cap, take_break
from Media.kubo_api import StorageUnavailable
from Practice.actions import fail_action
from Practice.chain import EVR, Party, PracticeError, to_sats
from Practice.models import ChainAction
from Quibloom.test_coin import APPLES, CID, FEE, CoinTestCase

from . import bank, options, play, proof
from .models import House, Round, Transfer

CHIP = 'PRACTICE/CHIP'


class BankTestCase(CoinTestCase):
    """A casino of its own coin, with chips for 0.01 EVR."""

    def setUp(self):
        super().setUp()
        self.vaults = cycle(('pot', 'reserve'))
        for target, stand_in in {
            'Lucky.bank.spendable_outputs': self.outputs,
            'Lucky.bank.user_party': lambda user: Party({user.username: 'key'}, user.username),
            'Lucky.bank.user_addresses': lambda user: [user.username],
            'Lucky.bank.new_vault': lambda: self.address(f'casino-{next(self.vaults)}{House.objects.count() + 1}'),
            'Lucky.bank.store_asset_metadata': self.store,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def store(self, document):
        if document.get('practice', {}).get('agreement') == 'casino chips':
            self.published['chips'] = document
            return 'chips'
        return super().store(document)

    def open_house(self, source=House.FROM_NEW, title='Night Garden', **values):
        settings = {key: values.pop(key) for key in list(values) if key in options.BY_KEY}
        house = bank.create_house(
            self.staff, title=title, source=source, options={**options.to_json(options.defaults()), **settings}, **values,
        )
        self.confirm()
        return bank.refresh_house(house)

    def confirm(self):
        ChainAction.objects.filter(status='sent').update(status='confirmed')
        bank.settle()

    def seat(self, house, user=None):
        return play.fresh(play.seat_of(house, user or self.anna))

    def give(self, house, chips, user=None):
        """Chips at a seat, bought for EVR."""
        user = user or self.anna
        self.ledger[user.username, EVR] = self.ledger.get((user.username, EVR), 0) + to_sats(chips)
        bank.buy(house, user, chips)
        self.confirm()

    def spin(self, house, bet=10, game='lucky-lanterns', user=None, choice=''):
        return play.start(house, self.seat(house, user), game, to_sats(bet), choice, 'a word')

    def check_books(self, house):
        """The site never counts more than what lies at the addresses, nor less."""
        money = bank.check_money(house)
        self.assertEqual(money['should'], money['pot'])
        self.assertEqual(money['reserve_should'], money['reserve'])
        self.assertGreaterEqual(money['reserve'], money['refundable'])
        for seat in house.seats.all():
            rounds = sum(paid - staked for paid, staked in seat.rounds.filter(book__transfer=None, book__is_closed=False).values_list('paid_sats', 'staked_sats'))
            entries = sum(proof.open_entries(seat).values_list('amount_sats', flat=True))
            self.assertEqual(seat.balance_sats, seat.carried_sats + rounds + entries)


class OpeningTests(BankTestCase):
    def test_a_new_coin_goes_to_the_bank(self):
        house = self.open_house()
        self.assertEqual((house.status, house.coin, house.coin_name, house.bank_sats), ('open', CHIP, 'Chip', to_sats(bank.SUPPLY)))
        self.assertEqual(self.published['chips']['practice']['rules_hash'], house.rules_hash)
        self.check_books(house)

    def test_failing_frees_the_name(self):
        house = bank.create_house(self.staff, title='Night Garden', source=House.FROM_NEW, options=options.to_json(options.defaults()))
        fail_action(house.open_action, 'no')
        house.refresh_from_db()
        self.assertEqual((house.status, house.bank_sats), ('failed', 0))
        # The network never made the coin.
        del self.units[CHIP]
        self.open_house()

    def test_bank_from_a_wallet_can_be_taken_out_while_paused(self):
        house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='500')
        with self.assertRaisesMessage(PracticeError, 'Pause the casino first'):
            bank.withdraw(self.staff, house, '100')
        bank.set_paused(house, True)
        with self.assertRaisesMessage(PracticeError, 'The bank has 500'):
            bank.withdraw(self.staff, house, '501')
        bank.withdraw(self.staff, house, '100')
        self.confirm()
        self.check_books(house)
        self.assertEqual(self.ledger['staff', APPLES], to_sats(600))

    def test_bank_of_a_new_coin_stays(self):
        house = self.open_house()
        bank.set_paused(house, True)
        with self.assertRaisesMessage(PracticeError, 'only there to pay players'):
            bank.withdraw(self.staff, house, '100')

    def test_deposit_counts_once_it_is_in_a_block(self):
        house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='500')
        bank.deposit(self.staff, house, '50')
        house.refresh_from_db()
        self.assertEqual(house.bank_sats, to_sats(500))
        self.confirm()
        self.check_books(house)
        house.refresh_from_db()
        self.assertEqual(house.bank_sats, to_sats(550))


class ChipTests(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house()
        self.units[CHIP] = 0

    def test_buying(self):
        transfer = bank.buy(self.house, self.anna, 50)
        self.assertEqual((transfer.evr, self.seat(self.house).balance_sats), (Decimal('0.5'), 0))
        self.confirm()
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(50))
        self.assertEqual(self.ledger['casino-reserve1', EVR], to_sats('0.5'))
        self.confirm()
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(50))
        self.check_books(self.house)

    def test_a_purchase_that_never_happened(self):
        transfer = bank.buy(self.house, self.anna, 50)
        fail_action(transfer.action, 'no')
        self.house.refresh_from_db()
        self.assertEqual((self.seat(self.house).balance_sats, self.house.bank_sats), (0, to_sats(bank.SUPPLY)))

    def test_play_and_cash_out(self):
        self.give(self.house, 100)
        for _spin in range(30):
            if self.seat(self.house).balance_sats < to_sats(2):
                break
            self.spin(self.house, 2)
        self.check_books(self.house)
        left = self.seat(self.house).balance_sats
        transfer = bank.cash_out(self.house, self.anna)
        self.confirm()
        self.assertTrue(proof.check_proof(transfer.proof)[0])
        self.assertEqual(self.ledger['anna', CHIP], to_sats(transfer.amount))
        self.assertEqual(self.seat(self.house).balance_sats, left - to_sats(transfer.amount))
        self.assertLess(self.seat(self.house).balance_sats, to_sats(1))
        self.check_books(self.house)
        # What was paid out can come back.
        bank.bring(self.house, self.anna, transfer.amount)
        self.confirm()
        self.check_books(self.house)

    def test_changed_proofs_are_not_right(self):
        self.give(self.house, 100)
        self.spin(self.house, 10)
        document = bank.cash_out(self.house, self.anna, 5).proof
        for change in (
            lambda fake: fake.update(end='1000', amount='1000'),
            lambda fake: fake['books'][0].update(word='another'),
            lambda fake: fake['books'][0].update(secret='00' * 32),
            lambda fake: fake['books'][0]['rounds'][0].__setitem__(4, 10 ** 12),
            lambda fake: fake.pop('books'),
        ):
            import copy
            fake = copy.deepcopy(document)
            change(fake)
            self.assertFalse(proof.check_proof(fake)[0])

    def test_a_cash_out_that_never_happened_can_be_made_again(self):
        self.give(self.house, 100)
        self.spin(self.house, 10)
        first = bank.cash_out(self.house, self.anna, 5)
        with self.assertRaisesMessage(PracticeError, 'still on its way'):
            bank.cash_out(self.house, self.anna, 5)
        self.spin(self.house, 10)
        fail_action(first.action, 'no')
        self.ledger['casino-pot1', CHIP] += to_sats(5)
        self.ledger['anna', CHIP] -= to_sats(5)
        self.check_books(self.house)
        second = bank.cash_out(self.house, self.anna, 5)
        self.assertEqual(sum(len(book['rounds']) for book in second.proof['books']), 2)
        self.assertTrue(proof.check_proof(second.proof)[0])

    def test_ipfs_off(self):
        self.give(self.house, 100)
        with patch('Lucky.bank.store_asset_metadata', side_effect=StorageUnavailable), self.assertRaisesMessage(PracticeError, 'still at your seat'):
            bank.cash_out(self.house, self.anna)
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(100))

    def test_only_bought_chips_that_were_not_lost_can_be_sold_back(self):
        self.give(self.house, 100)
        seat = self.seat(self.house)
        type(seat).objects.filter(pk=seat.pk).update(lost_sats=to_sats(30))
        self.assertEqual(bank.most_out(self.seat(self.house), 'sell'), 70)
        with self.assertRaisesMessage(PracticeError, 'at most 70'):
            bank.sell(self.house, self.anna, 71)
        before = self.ledger['anna', EVR]
        sale = bank.sell(self.house, self.anna, 20)
        self.assertEqual((sale.evr, sale.proof['paid_in_evr']), (Decimal('0.2'), '0.2'))
        self.assertEqual(self.ledger['anna', EVR], before + to_sats('0.2') - to_sats(FEE))
        self.check_books(self.house)
        self.confirm()
        self.check_books(self.house)
        self.assertEqual(self.seat(self.house).refundable_sats, to_sats(50))
        # New chips don't pay for old losses.
        self.give(self.house, 10)
        self.assertEqual(self.seat(self.house).refundable_sats, to_sats(60))

    def test_brought_chips_have_no_claim_on_the_reserve(self):
        self.give(self.house, 100, self.ben)
        self.ledger['anna', CHIP] = to_sats(500)
        self.ledger['casino-pot1', CHIP] -= to_sats(500)
        House.objects.update(bank_sats=to_sats(bank.SUPPLY - 600))
        bank.bring(self.house, self.anna, 500)
        self.confirm()
        with self.assertRaisesMessage(PracticeError, 'no chips that can be sold back'):
            bank.sell(self.house, self.anna)
        self.check_books(self.house)

    def test_a_sale_that_never_happened(self):
        self.give(self.house, 100)
        sale = bank.sell(self.house, self.anna, 40)
        fail_action(sale.action, 'no')
        self.house.refresh_from_db()
        self.assertEqual((self.seat(self.house).refundable_sats, self.house.reserve_sats), (to_sats(100), to_sats(1)))

    def test_limits_and_breaks(self):
        self.ledger['anna', EVR] = to_sats(100)
        set_daily_cap(self.anna, Decimal(1))
        bank.buy(self.house, self.anna, 60)
        with self.assertRaisesMessage(PracticeError, 'daily limit'):
            bank.buy(self.house, self.anna, 60)
        self.confirm()
        take_break(self.anna, 'day')
        with self.assertRaisesMessage(PracticeError, 'taking a break'):
            bank.buy(self.house, self.anna, 10)
        with self.assertRaisesMessage(play.LuckyError, 'taking a break'):
            self.spin(self.house)
        bank.cash_out(self.house, self.anna)

    def test_paused(self):
        self.give(self.house, 100)
        bank.set_paused(self.house, True)
        with self.assertRaisesMessage(play.LuckyError, 'paused'):
            self.spin(self.house)
        with self.assertRaisesMessage(PracticeError, 'paused'):
            bank.buy(self.house, self.anna, 10)
        bank.cash_out(self.house, self.anna)

    def test_evr_as_the_coin(self):
        house = self.open_house(House.FROM_WALLET, 'River', coin=EVR, deposit='200', min_bet='0.01', max_bet='1', quib_chips='0')
        self.assertIsNone(house.reserve)
        with self.assertRaisesMessage(PracticeError, 'doesn\'t sell chips'):
            bank.buy(house, self.anna, 1)
        self.ledger['anna', EVR] = to_sats(10)
        bank.bring(house, self.anna, 5)
        self.confirm()
        play.start(house, self.seat(house), 'blackjack', to_sats('0.01'), '', 'word')
        play.finish_abandoned(timezone.now() + timedelta(days=1))
        transfer = bank.cash_out(house, self.anna)
        self.assertTrue(proof.check_proof(transfer.proof)[0])
        self.confirm()
        self.check_books(house)


class PlayTests(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='1000', min_bet='0.01', max_bet='10', risk_percent='1')
        self.give(self.house, 100)

    def test_bets_that_are_refused(self):
        for bet, reason in ((0, 'not a bet'), ('0.001', 'not a bet'), (11, 'The highest bet'), (5, 'The highest bet')):
            with self.assertRaisesMessage(play.LuckyError, reason):
                self.spin(self.house, bet)
        with self.assertRaisesMessage(play.LuckyError, 'enough chips'):
            self.spin(self.house, 1, 'blackjack', self.ben)
        with self.assertRaisesMessage(play.LuckyError, 'word of your own'):
            play.start(self.house, self.seat(self.house), 'blackjack', to_sats(1), '', ' ')
        self.assertFalse(Round.objects.exists())

    def test_the_bank_only_takes_what_it_can_pay(self):
        # 1% of the 900 that are left is 9, and blackjack can lose 4 times the bet.
        self.house.refresh_from_db()
        from .games import BY_SLUG
        self.assertEqual(play.highest_bet(self.house, BY_SLUG['blackjack']), to_sats('2.25'))
        House.objects.update(bank_sats=to_sats('3'))
        self.house.refresh_from_db()
        self.assertEqual(play.highest_bet(self.house, BY_SLUG['night-garden']), 0)
        with self.assertRaisesMessage(play.LuckyError, 'too low'):
            self.spin(self.house, '0.01', 'night-garden')

    def test_an_open_round_waits_and_counts_a_move_once(self):
        while True:
            round, result = self.spin(self.house, 1, 'blackjack')
            if not round.is_done:
                break
        with self.assertRaisesMessage(play.LuckyError, 'Finish your last round'):
            self.spin(self.house, '0.01')
        with self.assertRaisesMessage(PracticeError, 'Finish your round'):
            bank.cash_out(self.house, self.anna)
        self.assertGreater(play.at_risk(self.house), 0)
        seat = self.seat(self.house)
        play.move(self.house, seat, round.pk, 1, 'double')
        with self.assertRaisesMessage(play.LuckyError, 'moved on'):
            play.move(self.house, seat, round.pk, 1, 'double')
        round.refresh_from_db()
        self.assertEqual((round.is_done, round.staked_sats, play.at_risk(self.house)), (True, to_sats(2), 0))
        self.check_books(self.house)

    def test_every_game_keeps_the_books_right(self):
        from .games import GAMES
        self.add(self.staff.username, APPLES, to_sats(1000))
        bank.deposit(self.staff, self.house, '1000')
        self.confirm()
        self.house.refresh_from_db()
        for game in GAMES:
            for number in range(6):
                choice = game.choices[number % len(game.choices)][0] if game.choices else ''
                self.spin(self.house, '0.01', game.slug, choice=choice)
                play.finish_abandoned(timezone.now() + timedelta(days=1))
        self.check_books(self.house)
        self.assertTrue(proof.check_proof(bank.cash_out(self.house, self.anna).proof)[0])

    def test_a_secret_is_shown_only_when_its_book_ends(self):
        self.spin(self.house, '0.01')
        seat = self.seat(self.house)
        old = play.open_book(seat)
        new = play.reveal(self.house, seat)
        old.refresh_from_db()
        self.assertTrue(old.revealed_at)
        self.assertNotEqual(old.commitment, new.commitment)
        self.assertEqual(new.word, '')

    def test_a_seat_that_ran_empty_starts_over(self):
        self.spin(self.house, '0.01')
        seat = self.seat(self.house)
        # As if the rest was lost.
        House.objects.filter(pk=self.house.pk).update(bank_sats=F('bank_sats') + seat.balance_sats)
        type(seat).objects.filter(pk=seat.pk).update(balance_sats=0)
        self.give(self.house, 10)
        self.check_books(self.house)
        self.assertEqual(bank.cash_out(self.house, self.anna).proof['books'], [])
