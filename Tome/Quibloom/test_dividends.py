from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.urls import reverse

from Practice.actions import fail_action
from Practice.chain import EVR, NodeUnavailable, to_amount, to_sats
from Practice.models import ChainAction
from Wallet.models import UserWallet, WalletAddress
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import dividends
from .models import Dividend, DividendShare, Garden
from .test_coin import FEE, SPARK, CoinTestCase


class DividendTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        for target, stand_in in {
            'Quibloom.dividends.spendable_outputs': self.outputs,
            'Quibloom.dividends.call': self.ask,
            'Quibloom.dividends._resolve_burn_address': lambda key: 'burn',
            'Quibloom.dividends.user_addresses': lambda user: [user.username],
            'Quibloom.dividends.timezone.now': lambda: self.moment,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.moment = datetime.now(timezone.utc)
        self.garden = self.create()
        self.ledger['pot1', SPARK] = 0
        self.wait(1)

    def ask(self, method, name):
        self.assertEqual(method, 'listaddressesbyasset')
        return {address: float(to_amount(sats)) for (address, asset), sats in self.ledger.items() if asset == name and sats}

    def wait(self, days):
        self.moment += timedelta(days=days)

    def hold(self, **amounts):
        for name, amount in amounts.items():
            self.ledger[name, SPARK] = to_sats(amount)

    def collected(self, amount):
        """Upkeep that players paid."""
        self.add('upkeep1', EVR, to_sats(amount))

    def pay(self):
        sent = dividends.pay_due(self.garden)
        self.garden = Garden.objects.get(pk=self.garden.pk)
        return sent

    def evr(self, name):
        return self.held(name, EVR)

    def test_by_how_much_everyone_holds(self):
        self.hold(outside=300, other=100, pot1=5000, burn=700, treasury=50)
        self.collected(10)
        self.assertEqual((self.pay(), Dividend.objects.count()), (0, 0))
        self.wait(30)
        self.assertEqual(self.pay(), 1)
        dividend = Dividend.objects.get()
        self.assertEqual((dividend.holders, dividend.counted), (2, 400))
        self.assertEqual(self.evr('outside'), 3 * self.evr('other'))
        # Nothing appears or disappears, and nobody but the dividend paid the fee.
        self.assertEqual(self.evr('outside') + self.evr('other') + self.evr('upkeep1') + FEE, 10)
        self.assertEqual((self.payers, self.evr('pot1'), self.evr('burn')), (['upkeep1'], 0, 0))
        self.assertGreater(self.evr('other'), Decimal('2.4'))
        self.assertEqual((self.pay(), Dividend.objects.count()), (0, 1))

    def test_a_person_counts_once(self):
        wallet = UserWallet.objects.create(user=self.anna, name='anna', entropy='x')
        for number, name in enumerate(('anna', 'anna2')):
            WalletAddress.objects.create(
                wallet=wallet, network_mode='testnet', address=name, wif='k', account=0, index=number, is_change=False)
        self.hold(anna=10, anna2=30, outside=40)
        before = self.evr('anna')
        self.collected(4)
        self.wait(30)
        self.pay()
        self.assertEqual((self.evr('anna') - before, self.evr('anna2')), (0, self.evr('outside')))
        self.assertGreater(self.evr('anna2'), Decimal('1.9'))

    def test_small_shares_wait(self):
        self.hold(outside=100000, tiny=1)
        self.collected(50)
        self.wait(30)
        self.pay()
        owed = dividends.owed(self.garden)
        self.assertEqual((self.evr('tiny'), to_sats(self.evr('upkeep1')) >= owed > 0), (0, True))
        first = self.evr('outside')
        self.collected(60)
        self.wait(30)
        self.pay()
        # Both shares at once, and what was owed was not divided again.
        self.assertEqual((to_sats(self.evr('tiny')), dividends.owed(self.garden)), (
            sum(DividendShare.objects.filter(address='tiny').values_list('amount_sats', flat=True)), 0))
        self.assertLess(self.evr('outside') - first, 60)

    def test_when(self):
        self.hold(outside=1)
        due = dividends.next_at(self.garden)
        self.assertEqual(due, self.garden.created_at + timedelta(days=30))
        self.wait(28)
        self.pay()
        self.assertEqual((Dividend.objects.count(), self.garden.next_dividend_at), (0, None))
        # Nothing to divide, and then a long time without a visit.
        self.wait(2)
        self.pay()
        self.assertEqual((Dividend.objects.count(), self.garden.next_dividend_at), (0, due + timedelta(days=30)))
        self.collected(5)
        self.wait(100)
        call_command('refresh_quibloom', stdout=StringIO())
        self.garden.refresh_from_db()
        self.assertEqual((Dividend.objects.count(), self.garden.next_dividend_at), (1, due + timedelta(days=120)))

    def test_how_often_is_an_option(self):
        garden = self.orchard(options={'dividend_every': 'day'})
        self.assertEqual(dividends.every(garden), timedelta(days=1))
        self.refuses('choose one of these', lambda: self.create(title='Often', new_name='OFTEN', options={'dividend_every': 'hour'}))

    def test_refused_and_unknown(self):
        self.hold(outside=1)
        self.collected(5)
        self.wait(30)
        self.answers = [TransactionRejected('no')]
        with self.assertLogs('Quibloom.dividends', 'WARNING'):
            self.assertEqual(self.pay(), 0)
        owed = dividends.owed(self.garden)
        self.assertEqual((self.evr('outside'), owed > 0), (0, True))
        self.answers = [BroadcastUncertain('lost')]
        self.assertEqual((self.pay(), dividends.owed(self.garden)), (0, 0))
        # Nobody knows whether it was sent, so nothing else happens until that is clear.
        self.collected(5)
        self.wait(30)
        self.assertEqual((self.pay(), Dividend.objects.count()), (0, 1))
        fail_action(ChainAction.objects.get(status='sending'), 'lost')
        self.assertEqual(dividends.owed(self.garden), owed)
        self.assertEqual((self.pay(), Dividend.objects.count(), dividends.owed(self.garden)), (1, 2, 0))
        self.assertGreater(self.evr('outside'), Decimal('9.9'))
        self.assertGreaterEqual(self.evr('upkeep1'), 0)

    def test_the_node_is_off(self):
        self.wait(30)
        with patch('Quibloom.dividends.call', side_effect=NodeUnavailable('off')), self.assertLogs('Quibloom.dividends', 'WARNING'):
            self.assertEqual(self.pay(), 0)
        self.assertIsNone(self.garden.next_dividend_at)

    def test_many_holders(self):
        self.hold(**{f'holder{number}': 1 for number in range(7)})
        self.collected(7)
        self.wait(30)
        with patch('Quibloom.dividends.SHARES_AT_ONCE', 3), patch('Quibloom.dividends.coin.fee_for', return_value=3 * FEE):
            self.assertEqual(self.pay(), 3)
        self.assertEqual((len({self.evr(f'holder{number}') for number in range(7)}), dividends.owed(self.garden)), (1, 0))

    def test_a_game_with_evr_has_none(self):
        garden = self.create(title='In EVR', coin_choice='existing', coin=EVR, deposit='5')
        self.wait(400)
        self.assertEqual((garden.upkeep_vault, dividends.pay_due(garden), dividends.summary(garden)), (None, 0, None))

    def test_what_people_read(self):
        self.hold(anna=1, ben=1)
        self.collected(5)
        self.wait(30)
        self.pay()
        found = dividends.summary(self.garden, self.anna)
        self.assertEqual((found['every'], found['mine'] * 2, found['waiting']), (30, found['paid'], 0))
        action = ChainAction.objects.get(kind='quibloom_dividend')
        self.assertEqual(found['recent'][0].txids, [action.txid])
        self.client.force_login(self.anna)
        with patch('Quibloom.views.coin.garden_stats', side_effect=NodeUnavailable('off')):
            page = self.client.get(reverse('quibloom_coin', args=[self.garden.pk]))
        self.assertContains(page, 'Spark pays dividends')
        self.assertContains(page, 'Paid to you')
        self.assertContains(page, action.txid)
