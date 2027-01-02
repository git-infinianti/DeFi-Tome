"""The Quibery rate: admins set it, it is written down, and the games that follow it move with it."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from Chain import ledger, ledger_testing
from Chain.models import LedgerEntry
from Frontier import burning, certificates, deeds, granary
from Frontier.clock import DAY
from Frontier.models import Deed, Granary
from Frontier.testing import TownCase
from Frontier.turn import TownError, take_turn
from Quibery import bank, money
from Quibery.models import ReferenceRate

YEAR = 365 * DAY


@deeds.deed('test_fee')
def _fee(turn, data):
    burning.pay_fee(turn, turn.me, data['sats'])
    turn.note('fee')
class _Storage:
    """The money record's file storage, without an IPFS node. Usable as NOT_PUBLISHED.start() or `with NOT_PUBLISHED:`."""

    def start(self):
        self._context = ledger_testing.fake_storage()
        self._context.__enter__()

    def stop(self):
        self._context.__exit__(None, None, None)

    def __enter__(self):
        self.start()

    def __exit__(self, *exc):
        self.stop()


NOT_PUBLISHED = _Storage()


class RateTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        NOT_PUBLISHED.start()
        self.addCleanup(NOT_PUBLISHED.stop)

    def test_the_default_gives_the_games_own_rates(self):
        self.assertEqual(bank.reference_rate(network='testnet'), Decimal('4.00'))
        self.assertEqual(bank.rate_history('testnet'), [])
        self.assertEqual(bank.plus(bank.DEFAULT, Decimal(-2)), Decimal('2.00'))
        self.assertEqual(bank.plus(Decimal('1'), Decimal(-2)), Decimal(0), 'never below 0')

    def test_setting_it_writes_a_chain_of_changes(self):
        first = bank.set_rate('4.5', self.admin, 'Prices in towns rise fast', network='testnet')
        second = bank.set_rate('5.25', self.admin, 'They still do', network='testnet', now=first.set_at + timedelta(days=1))
        self.assertEqual(bank.reference_rate(network='testnet'), Decimal('5.25'))
        self.assertEqual(bank.reference_rate(network='mainnet'), Decimal('4.00'), 'test coins and real coins never mix')
        self.assertEqual(bank.reference_rate(network='testnet', at=first.set_at + timedelta(hours=1)), Decimal('4.50'))
        self.assertEqual(bank.reference_rate(network='testnet', at=first.set_at - timedelta(hours=1)), Decimal('4.00'))
        self.assertEqual(first.document['before'], '')
        self.assertEqual(second.document['before'], first.digest)
        self.assertEqual(second.document['previous_percent'], '4.50')
        self.assertEqual(second.digest, bank.digest(second.document))
        self.assertNotIn('boss', str(second.document), 'no username is written down')
        self.assertEqual([percent for _at, percent in bank.rate_history('testnet')], [Decimal('4.50'), Decimal('5.25')])
        lines = LedgerEntry.objects.filter(kind=ledger.RULE, place='quibery').order_by('number')
        self.assertEqual([(line.cid, line.what) for line in lines], [(first.cid, 'The Quibery rate'), (second.cid, 'The Quibery rate')])
        said = ledger.as_data(lines.last())['statement']
        self.assertEqual((said['rule'], said['before'], said['after'], said['reason'], said['by']),
                         ('quibery_rate', '4.50', '5.25', 'They still do', ledger.ADMIN))
        self.assertIsNone(ledger.check(LedgerEntry.objects.order_by('number')))

    def test_without_file_storage_nothing_changes(self):
        NOT_PUBLISHED.stop()
        try:
            with ledger_testing.storage_off(), self.assertRaises(bank.BankError):
                bank.set_rate('5', self.admin, 'why', network='testnet')
        finally:
            NOT_PUBLISHED.start()
        self.assertFalse(ReferenceRate.objects.exists())
        self.assertFalse(LedgerEntry.objects.exists())

    def test_what_cannot_be_set(self):
        for wrong in ('', 'x', '-1', '50.01', '4.125', 'nan'):
            with self.assertRaises(bank.BankError, msg=wrong):
                bank.set_rate(wrong, self.admin, 'why', network='testnet')
        with self.assertRaises(bank.BankError):
            bank.set_rate('5', self.admin, '   ', network='testnet')
        with self.assertRaises(bank.BankError):
            bank.set_rate('4', self.admin, 'no change', network='testnet')
        with self.assertRaises(bank.BankError):
            bank.set_rate('9.01', self.admin, 'too big a step', network='testnet')
        self.assertFalse(ReferenceRate.objects.exists())

    def test_the_page(self):
        self.client.force_login(self.admin)
        page = self.client.get('/arcade/quibery/bank/')
        self.assertContains(page, 'The Quibery rate: 4.00% a year')
        self.assertContains(page, 'Set the rate')
        self.client.post('/arcade/quibery/bank/', {'percent': '4.75', 'reason': 'Testing', 'confirm_password': 'wrong'})
        self.assertFalse(ReferenceRate.objects.exists(), 'not without the password')
        self.client.post('/arcade/quibery/bank/', {'percent': '4.75', 'reason': 'Testing', 'confirm_password': 'x'})
        record = self.client.get('/arcade/quibery/bank/record.json').json()
        self.assertEqual(record['percent_now'], '4.75')
        self.assertEqual(record['changes'][0]['document']['reason'], 'Testing')
        self.assertContains(self.client.get('/arcade/quibery/bank/'), 'Testing')

    def test_a_player_cannot_set_it(self):
        player = get_user_model().objects.create_user('ann', 'ann@example.com', 'x')
        self.client.force_login(player)
        self.assertNotContains(self.client.get('/arcade/quibery/bank/'), 'Set the rate')
        self.client.post('/arcade/quibery/bank/', {'percent': '6', 'reason': 'mine', 'confirm_password': 'x'})
        self.assertFalse(ReferenceRate.objects.exists())


class TownTests(TownCase):
    CHOSEN = {'follows_reference': True, 'fee_burn_percent': 30}

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        NOT_PUBLISHED.start()
        self.addCleanup(NOT_PUBLISHED.stop)
        super().setUp()
        self.ann, self.bob = self.player(coin=10_000), self.player(coin=10_000)

    def set_rate(self, percent):
        now = timezone.now() + timedelta(seconds=ReferenceRate.objects.count())
        return bank.set_rate(percent, self.admin, 'test', network='testnet', now=now)

    def books(self):
        with take_turn(self.land) as turn:
            return granary.Books(turn)

    def test_a_new_town_starts_with_the_rate_in_force(self):
        self.assertEqual(Granary.objects.get(land=self.land).reference, '4.00')
        self.assertEqual([float(one) for one in self.books().rates], [2.0, 12.0, 60.0], 'the defaults, as before')
        self.assertEqual(self.see()['granary']['quibery_rate'], '4.00')

    def test_a_change_is_a_deed_and_interest_before_it_keeps_the_old_rate(self):
        with take_turn(self.land, self.bob) as turn:
            from Frontier.models import Loan
            loan = Loan.objects.create(land=self.land, settler=turn.settler, began=turn.now)
            granary.Books(turn).lend(loan, 1_000 * 100_000_000)
            loan.save()
            turn.note('borrow')
        self.wait(YEAR // 2)
        index_before = self.books().row.index
        self.set_rate('6')
        self.assertTrue(Deed.objects.filter(land=self.land, body__contains='"what":"quibery_rate"').exists())
        self.assertEqual(Granary.objects.get(land=self.land).reference, '6.00')
        books = self.books()
        self.assertEqual([float(one) for one in books.rates], [4.0, 14.0, 62.0])
        self.assertEqual(books.row.index, index_before, 'half a year grew at the old rate, and nothing since')
        self.assertFalse(bank.town_catch_up(self.land), 'nothing to catch up on')

    def test_a_town_that_missed_a_change_catches_up(self):
        with patch('Quibery.bank.pass_on', lambda network=None: None):
            self.set_rate('3')
        self.assertEqual(Granary.objects.get(land=self.land).reference, '4.00')
        self.wait(DAY)
        self.assertEqual(Granary.objects.get(land=self.land).reference, '3.00')

    def test_fixed_savings_follow_and_keep_their_rate(self):
        self.assertEqual([term['rate'] for term in self.see()['certificates']['terms']], ['4.5', '5.2', '6', '7.5'])
        self.do(self.ann, 'fix_savings', days=365, amount=100)
        self.set_rate('2')
        self.assertEqual([term['rate'] for term in self.see()['certificates']['terms']], ['2.5', '3.2', '4', '5.5'])
        self.assertEqual(self.see(self.ann)['certificates']['mine'][0]['interest'], '7.5', 'a certificate keeps its rate')

    def test_the_money_page_has_every_coin_and_the_rate(self):
        coin = self.land.wares['coin'].asset
        ledger.note(ledger.MINT, coin=coin, amount=Decimal(1_000_000), place=f'frontier:{self.land.pk}', what='Town coin', by=ledger.SITE)
        ledger.note(ledger.BURN, coin=coin, amount=Decimal(250), place=f'frontier:{self.land.pk}', what='Burned', by='Eaddress')
        data = {'sats': 1_000 * 100_000_000}
        with take_turn(self.land, self.ann, deed=('test_fee', data)) as turn:
            _fee(turn, data)
        self.set_rate('4.25')
        row = next(one for one in money.coins('testnet') if one['coin'] == coin)
        locked = Decimal(burning.destroyed(self.land)) / 100_000_000
        self.assertGreater(locked, 0)
        self.assertEqual((row['made'], row['destroyed'], row['locked']), (Decimal(1_000_000), Decimal(250), locked))
        self.assertEqual(row['circulating'], Decimal(1_000_000) - 250 - locked)
        self.assertEqual(row['games'], [f'Quib Frontier {self.land.title}'])
        page = self.client.get('/money/')
        self.assertContains(page, 'The Quibery rate: 4.25% a year')
        self.assertContains(page, coin)
        self.assertContains(page, 'In circulation')

    def test_a_deed_with_a_wrong_rate_is_refused(self):
        for wrong in ({'percent': '51'}, {'percent': 'x'}, {'percent': '4.001'}, {}):
            with self.assertRaises(TownError):
                with take_turn(self.land, deed=('quibery_rate', wrong)) as turn:
                    granary.follow(turn, wrong)


class OldTownTests(TownCase):
    CHOSEN = {'follows_reference': False}

    def test_a_town_that_keeps_its_own_rates(self):
        admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        with NOT_PUBLISHED:
            bank.set_rate('9', admin, 'test', network='testnet')
        self.assertEqual(Granary.objects.get(land=self.land).reference, '')
        with take_turn(self.land) as turn:
            self.assertEqual([float(one) for one in granary.Books(turn).rates], [2.0, 12.0, 60.0])
            self.assertEqual(certificates.rate_for(turn, 365), Decimal('7.5'))
        self.assertFalse(Deed.objects.filter(land=self.land, body__contains='"what":"quibery_rate"').exists())


class QuibloomTests(TestCase):
    """Interest in a game that follows the rate, one that keeps its own, and the coin's interest in a game of EVR."""

    def garden(self, **chosen):
        from Quibloom import options
        from Quibloom.models import Garden
        values = options.to_json({**options.defaults(), **chosen})
        garden = Garden(network_mode='testnet', title='Garden', coin='SPARK', coin_name='Spark', options=values, status='open')
        return garden

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        NOT_PUBLISHED.start()
        self.addCleanup(NOT_PUBLISHED.stop)

    def rates(self, garden, kind='evr'):
        from Quibloom import interest
        return [rate for _days, rate in interest.rates(interest.values_for(garden), kind)]

    def test_interest_follows_with_its_margins(self):
        following = self.garden()
        self.assertEqual(self.rates(following), [Decimal('4.5'), Decimal('5.2'), Decimal(6), Decimal('7.5')], 'as before at 4%')
        bank.set_rate('6', self.admin, 'test', network='testnet')
        self.assertEqual(self.rates(following), [Decimal('6.50'), Decimal('7.20'), Decimal('8.00'), Decimal('9.50')])
        self.assertEqual(self.rates(following, 'coin'), self.rates(following))
        own = self.garden(interest_follows_reference=False)
        self.assertEqual(self.rates(own), [Decimal('4.5'), Decimal('5.2'), Decimal(6), Decimal('7.5')])

    def test_what_a_game_does_not_pay_stays_0(self):
        from Quibloom import options
        garden = self.garden(**{key: Decimal(0) for key in options.BY_KEY if key.startswith('interest_coin_')})
        bank.set_rate('6', self.admin, 'test', network='testnet')
        self.assertEqual(self.rates(garden, 'coin'), [0, 0, 0, 0])
        self.assertEqual(self.rates(garden)[0], Decimal('6.50'))

    def test_a_game_from_before_keeps_its_rates(self):
        from Quibloom import options
        garden = self.garden()
        garden.options = {key: value for key, value in garden.options.items() if 'follows' not in key and 'margin' not in key}
        bank.set_rate('1', self.admin, 'test', network='testnet')
        self.assertEqual(self.rates(garden), [Decimal('4.5'), Decimal('5.2'), Decimal(6), Decimal('7.5')])
        self.assertIsNone(bank.for_quibloom(garden))
        self.assertIn('interest_follows_reference', options.BY_KEY)
