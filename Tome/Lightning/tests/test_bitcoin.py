from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from Lightning import bitcoin, lnd
from Lightning.errors import LightningError
from Lightning.models import BitcoinAddress
from User.testing import confirm_password_recently
from Wallet.models import UserWallet
from Wallet.replacement import replace_wallet, replacement_side_effects

# From the words "abandon ... about", on m/84'/1'/0'/0/0.
ADDRESS = 'tb1q6rz28mcfaxtmd6v789l9rrlrusdprr9pqcpvkl'
OTHER = 'tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx'
READY = {'LIGHTNING_LND_URL': 'https://127.0.0.1:1', 'LIGHTNING_LND_WALLET_MACAROON': 'ab' * 30}


def coin(sats, confirmations=1, number=1):
    return lnd.Coin(f'{number:064x}', 0, sats, confirmations)


class FakeNode:
    host, port = 'node', 1

    def __init__(self, *coins):
        self.found, self.sent, self.watched, self.trouble = list(coins), [], [], None
        self.network, self.synced, self.listed = 'signet', True, []

    def info(self):
        return lnd.NodeInfo('node', '02', self.network, self.synced)

    def watch(self, public_key):
        self.watched.append(public_key)

    def coins(self, address):
        return self.found

    def transactions(self):
        return self.listed

    def funds(self):
        return 5000, 7000

    def deposit_address(self):
        return OTHER

    def publish(self, raw):
        if self.trouble:
            raise self.trouble
        self.sent.append(raw)


class AddressTests(SimpleTestCase):
    def test_output_scripts(self):
        # From the BIPs 173 and 350.
        for address, script in (
            (OTHER, '0014751e76e8199196d454941c45d1b3a323f1433bd6'),
            (OTHER.upper(), '0014751e76e8199196d454941c45d1b3a323f1433bd6'),
            ('tb1qqqqqp399et2xygdj5xreqhjjvcmzhxw4aywxecjdzew6hylgvsesrxh6hy',
             '0020000000c4a5cad46221b2a187905e5266362b99d5e91c6ce24d165dab93e86433'),
            ('tb1pqqqqp399et2xygdj5xreqhjjvcmzhxw4aywxecjdzew6hylgvsesf3hn0c',
             '5120000000c4a5cad46221b2a187905e5266362b99d5e91c6ce24d165dab93e86433'),
            ('mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn', '76a914243f1394f44554f4ce3fd68649c19adc483ce92488ac'),
            ('2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc', 'a9144e9f39ca4688ff102128ea4ccda34105324305b087'),
        ):
            self.assertEqual(bitcoin.output_script(address, 'signet').hex(), script)

    def test_other_addresses_are_refused(self):
        for address in (
            '', 'x', '1', 'tb1', OTHER[:-1] + 'q', OTHER[:-1], 'T' + OTHER[1:],
            'bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu', '1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2',
            '3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy', 'bcrt1q6rz28mcfaxtmd6v789l9rrlrusdprr9pz3cppk',
            'tb1qqqqqp399et2xygdj5xreqhjjvcmzhxw4aywxecjdzew6hylgvsesf3hn0c',
        ):
            with self.subTest(address), self.assertRaises(LightningError):
                bitcoin.output_script(address, 'signet')

    def test_choosing_coins(self):
        script = b'x' * 22
        coins = [coin(1000), coin(5000), coin(3000)]
        chosen, sats, change = bitcoin._choose(coins, 4000, script, script, 2)
        self.assertEqual(([item.sats for item in chosen], sats), ([5000], 4000))
        self.assertEqual(change, 5000 - 4000 - bitcoin._fee(2, 1, script, script))
        # Change too small for its own output goes to the fee.
        self.assertEqual(bitcoin._choose(coins, 4500, script, script, 2)[2], 0)
        chosen, sats, change = bitcoin._choose(coins, None, script, script, 2)
        self.assertEqual((len(chosen), sats, change), (3, 9000 - bitcoin._fee(2, 3, script), 0))
        for sats in (9000, 10 ** 9):
            with self.assertRaisesRegex(LightningError, 'up to 8,5'):
                bitcoin._choose(coins, sats, script, script, 2)
        for few in ([], [coin(600)]):
            with self.assertRaises(LightningError):
                bitcoin._choose(few, None, script, script, 2)


@override_settings(**READY)
class WalletCase(TestCase):
    def setUp(self):
        cache.clear()
        self.anna = User.objects.create_user('anna', password='pw')
        UserWallet.objects.create(user=self.anna, name='main', entropy='00' * 16)
        self.node = FakeNode(coin(60_000), coin(40_000, 0, 2))
        patcher = patch('Lightning.lnd.wallet_node', lambda: self.node)
        patcher.start()
        self.addCleanup(patcher.stop)


class PaymentTests(WalletCase):
    def test_overview(self):
        found = bitcoin.overview(self.anna)
        self.assertEqual((found.address, found.ready_sats, found.coming_sats), (ADDRESS, 60_000, 40_000))
        record = BitcoinAddress.objects.get()
        self.assertEqual((record.user, record.address, record.sats), (self.anna, ADDRESS, 100_000))
        bitcoin.overview(self.anna)
        self.assertEqual(len(self.node.watched), 1)

    def test_words_and_passphrase_make_the_address(self):
        ben = User.objects.create_user('ben')
        UserWallet.objects.create(user=ben, name='main', entropy='00' * 16, passphrase='extra')
        self.assertNotEqual(bitcoin.derive(ben, 'signet')[0], ADDRESS)

    def test_real_bitcoin_is_refused_on_testnet(self):
        self.node.network = 'mainnet'
        for function in (bitcoin.overview, bitcoin.history, lambda user: bitcoin.send(user, OTHER, 1000)):
            with self.assertRaisesRegex(LightningError, 'real bitcoin'):
                function(self.anna)
        self.assertFalse(BitcoinAddress.objects.exists())

    def test_address_is_not_shown_before_the_node_follows_it(self):
        self.node.watch = lambda key: (_ for _ in ()).throw(lnd.LndUnavailable('away'))
        with self.assertRaises(LightningError):
            bitcoin.overview(self.anna)
        self.assertFalse(BitcoinAddress.objects.exists())

    def test_only_confirmed_coins_are_sent(self):
        with self.assertRaisesRegex(LightningError, 'up to 59,'):
            bitcoin.send(self.anna, OTHER, 70_000)
        txid, sats = bitcoin.send(self.anna, OTHER, 1000)
        self.assertEqual((len(txid), sats, len(self.node.sent)), (64, 1000, 1))

    def test_what_is_not_sent(self):
        for address, sats in ((OTHER, 545), (ADDRESS, 1000), (ADDRESS.upper(), 1000), ('nowhere', 1000)):
            with self.subTest(address), self.assertRaises(LightningError):
                bitcoin.send(self.anna, address, sats)
        with self.assertRaises(LightningError):
            bitcoin.send_to_node(self.anna, 1000)
        self.node.synced = False
        with self.assertRaisesRegex(LightningError, 'catching up'):
            bitcoin.send(self.anna, OTHER, 1000)
        self.assertEqual(self.node.sent, [])

    def test_unclear_and_clear_refusals(self):
        self.node.trouble = lnd.LndUnavailable('?')
        with self.assertRaises(bitcoin.PaymentUncertain):
            bitcoin.send(self.anna, OTHER, 1000)
        self.node.trouble = lnd.LndRefused('no')
        with self.assertRaisesRegex(LightningError, 'nothing was sent'):
            bitcoin.send(self.anna, OTHER, 1000)

    def test_replacing_the_wallet_changes_the_address(self):
        bitcoin.overview(self.anna)
        self.assertTrue(any('100,000 test sats' in effect for effect in replacement_side_effects(self.anna)))
        replace_wallet(self.anna)
        self.assertFalse(BitcoinAddress.objects.exists())
        self.assertNotEqual(bitcoin.overview(User.objects.get()).address, ADDRESS)


class PageTests(WalletCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.anna)
        confirm_password_recently(self.client)
        self.page = reverse('lightning_bitcoin')

    def send(self, **changes):
        data = {'address': OTHER, 'sats': '1000', 'form_id': 'one', 'fee_rate': '2', 'confirm_password': 'pw', **changes}
        return self.client.post(changes.pop('url', self.page), data, follow=True)

    def test_page_and_card(self):
        def output(address, sats):
            return {'address': address, 'amount': str(sats), 'output_index': '0'}

        when = str(int(datetime(2026, 12, 28, tzinfo=UTC).timestamp()))
        self.node.listed = [
            {'tx_hash': 'aa', 'num_confirmations': 3, 'time_stamp': when, 'output_details': [output(ADDRESS, 5000)],
             'previous_outpoints': [{'outpoint': 'zz:0'}]},
            {'tx_hash': 'bb', 'num_confirmations': 0, 'time_stamp': when, 'output_details': [output(OTHER, 4000)],
             'previous_outpoints': [{'outpoint': 'aa:0'}]},
            {'tx_hash': 'cc', 'num_confirmations': 2, 'time_stamp': when, 'output_details': [output(OTHER, 77)],
             'previous_outpoints': [{'outpoint': 'yy:0'}]},
        ]
        self.assertEqual([row['sats'] for row in bitcoin.history(self.anna)], [-5000, 5000])
        page = self.client.get(self.page)
        for text in (ADDRESS, '60,000', 'Sent 5,000 sats', 'Received 5,000 sats', 'faucet.coinbin.org'):
            self.assertContains(page, text)
        self.assertNotContains(page, 'Only staff see this')
        self.assertContains(self.client.get(reverse('lightning_bitcoin_card')), ADDRESS)
        self.assertContains(self.client.get(reverse('portfolio')), 'data-bitcoin-card')

    def test_one_form_is_one_payment(self):
        self.assertContains(self.send(), '1,000 sats are on their way')
        self.assertContains(self.send(), 'already sent once')
        self.send(form_id='two', sats='', everything='on')
        self.assertEqual(len(self.node.sent), 2)

    def test_password_is_always_asked_for(self):
        for password in ('', 'wrong'):
            self.send(confirm_password=password)
        self.assertEqual(self.node.sent, [])

    def test_wrong_forms(self):
        for changes in ({'sats': ''}, {'sats': '0'}, {'sats': '1.5'}, {'address': ''}, {'form_id': ''}, {'fee_rate': ''}):
            with self.subTest(changes):
                self.assertEqual(self.send(**changes).status_code, 200)
        self.assertEqual(self.node.sent, [])

    def test_moving_to_the_node_is_for_staff(self):
        url = reverse('lightning_bitcoin_to_node')
        self.assertEqual(self.send(url=url).status_code, 404)
        self.anna.is_staff = True
        self.anna.save()
        self.assertContains(self.client.get(self.page), 'Only staff see this')
        self.assertContains(self.send(url=url), 'are on their way')
        self.assertEqual(len(self.node.sent), 1)

    def test_node_is_away(self):
        self.node.info = lambda: (_ for _ in ()).throw(lnd.LndUnavailable('The node is away.'))
        for url in (self.page, reverse('lightning_bitcoin_card')):
            self.assertContains(self.client.get(url), 'The node is away.')

    @override_settings(LIGHTNING_LND_WALLET_MACAROON='')
    def test_not_set_up(self):
        self.assertEqual(self.client.get(self.page).status_code, 404)
        self.assertNotContains(self.client.get(reverse('portfolio')), 'Test bitcoin')
