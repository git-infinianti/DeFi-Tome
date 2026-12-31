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

from . import dividends, interest
from .models import Dividend, DividendShare, Garden
from .test_coin import FEE, SPARK, CoinTestCase


class DividendTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        for target, stand_in in {
            'Quibloom.dividends.spendable_outputs': self.outputs,
            'Quibloom.dividends.call': self.ask,
            'Quibloom.interest.balance': self.held,
            'Quibloom.fund.balance': self.held,
            'Quibloom.dividends._resolve_burn_address': lambda key: 'burn',
            'Quibloom.dividends.user_addresses': lambda user: [user.username],
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.garden = self.create()
        self.ledger['pot1', SPARK] = 0
        self.before_interest()

    def ask(self, method, name):
        self.assertEqual(method, 'listaddressesbyasset')
        return {address: float(to_amount(sats)) for (address, asset), sats in self.ledger.items() if asset == name and sats}

    def before_interest(self):
        """As the update finds a game that was open already."""
        Garden.objects.filter(pk=self.garden.pk).update(pays_dividends=True)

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
        self.assertEqual(self.pay(), 1)
        self.assertFalse(self.garden.pays_dividends)
        dividend = Dividend.objects.get()
        self.assertEqual((dividend.holders, dividend.counted), (2, 400))
        self.assertEqual(self.evr('outside'), 3 * self.evr('other'))
        # Nothing appears or disappears, and nobody but the dividend paid the fee.
        self.assertEqual(self.evr('outside') + self.evr('other') + self.evr('upkeep1') + FEE, 10)
        self.assertEqual((self.payers, self.evr('pot1'), self.evr('burn')), (['upkeep1'], 0, 0))
        self.assertGreater(self.evr('other'), Decimal('2.4'))
        # Only once. What comes in from now on is for interest.
        self.collected(5)
        self.assertEqual((self.pay(), Dividend.objects.count()), (0, 1))

    def test_a_person_counts_once(self):
        wallet = UserWallet.objects.create(user=self.anna, name='anna', entropy='x')
        for number, name in enumerate(('anna', 'anna2')):
            WalletAddress.objects.create(
                wallet=wallet, network_mode='testnet', address=name, wif='k', account=0, index=number, is_change=False)
        self.hold(anna=10, anna2=30, outside=40)
        before = self.evr('anna')
        self.collected(4)
        self.pay()
        self.assertEqual((self.evr('anna') - before, self.evr('anna2')), (0, self.evr('outside')))
        self.assertGreater(self.evr('anna2'), Decimal('1.9'))

    def test_small_shares_wait(self):
        self.hold(outside=100000, tiny=1)
        self.collected(50)
        self.pay()
        owed = dividends.owed(self.garden)
        self.assertEqual((self.evr('tiny'), to_sats(self.evr('upkeep1')) >= owed > 0), (0, True))
        # They stay reserved, and are not promised as interest.
        interest.look(self.garden)
        self.assertEqual(self.garden.interest_evr_left, to_sats(self.evr('upkeep1')) - owed)

    def test_nothing_is_promised_before_it_is_paid(self):
        self.hold(outside=1)
        self.collected(5)
        interest.look(self.garden)
        self.assertEqual(self.garden.interest_evr_left, 0)
        call_command('refresh_quibloom', stdout=StringIO())
        self.assertEqual(Dividend.objects.count(), 1)
        self.assertGreater(self.evr('outside'), Decimal('4.9'))

    def test_too_little_to_divide_pays_interest(self):
        self.hold(outside=1)
        self.collected('0.011')
        self.assertEqual((self.pay(), Dividend.objects.count(), self.garden.pays_dividends), (0, 0, False))
        interest.look(self.garden)
        self.assertEqual(self.garden.interest_evr_left, to_sats('0.011'))

    def test_new_games_have_none(self):
        self.assertFalse(self.orchard().pays_dividends)
        self.assertNotIn('dividends', self.published[self.garden.metadata_cid]['practice'])
        self.assertIn('interest', self.published[self.garden.metadata_cid]['practice'])

    def test_refused_and_unknown(self):
        self.hold(outside=1)
        self.collected(5)
        self.answers = [TransactionRejected('no')]
        with self.assertLogs('Quibloom.dividends', 'WARNING'):
            self.assertEqual(self.pay(), 0)
        owed = dividends.owed(self.garden)
        self.assertEqual((self.evr('outside'), owed > 0), (0, True))
        self.answers = [BroadcastUncertain('lost')]
        self.assertEqual((self.pay(), dividends.owed(self.garden)), (0, 0))
        # Nobody knows whether it was sent, so nothing is promised of it until that is clear.
        interest.look(self.garden)
        self.assertLess(self.garden.interest_evr_left, to_sats('0.05'))
        self.assertEqual((self.pay(), Dividend.objects.count()), (0, 1))
        fail_action(ChainAction.objects.get(status='sending'), 'lost')
        self.assertEqual(dividends.owed(self.garden), owed)
        self.assertEqual((self.pay(), Dividend.objects.count(), dividends.owed(self.garden)), (1, 1, 0))
        self.assertGreater(self.evr('outside'), Decimal('4.9'))
        self.assertGreaterEqual(self.evr('upkeep1'), 0)

    def test_the_node_is_off(self):
        with patch('Quibloom.dividends.call', side_effect=NodeUnavailable('off')), self.assertLogs('Quibloom.dividends', 'WARNING'):
            self.assertEqual(self.pay(), 0)
        self.assertTrue(self.garden.pays_dividends)

    def test_many_holders(self):
        self.hold(**{f'holder{number}': 1 for number in range(7)})
        self.collected(7)
        with patch('Quibloom.dividends.SHARES_AT_ONCE', 3), patch('Quibloom.dividends.coin.fee_for', return_value=3 * FEE):
            self.assertEqual(self.pay(), 3)
        self.assertEqual((len({self.evr(f'holder{number}') for number in range(7)}), dividends.owed(self.garden)), (1, 0))

    def test_what_people_read(self):
        self.hold(anna=1, ben=1)
        self.collected(5)
        self.pay()
        found = dividends.summary(self.garden, self.anna)
        self.assertEqual((found['is_coming'], found['mine'] * 2, found['waiting']), (False, found['paid'], 0))
        action = ChainAction.objects.get(kind='quibloom_dividend')
        self.assertEqual(found['recent'][0].txids, [action.txid])
        self.client.force_login(self.anna)
        with patch('Quibloom.views.coin.garden_stats', side_effect=NodeUnavailable('off')):
            page = self.client.get(reverse('quibloom_coin', args=[self.garden.pk]))
        self.assertContains(page, 'Dividends that were paid')
        self.assertContains(page, 'Paid to you')
        self.assertContains(page, action.txid)
