"""Real and test coins never mix: every record, address, invoice and node belongs to one network."""
import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from Lightning import bitcoin, buyer, chain, earnings, lnd, market, offers, seller, worker
from Lightning.errors import LightningError
from Lightning.models import BitcoinAddress, LightningListing, LightningPurchase, LightningSale, SharedOffer
from Settings.networks import set_site_network
from Tome.rpc_client import get_active_network_mode, using_network_mode

from .fakes import FakeNode, TradeTestCase
from .test_bitcoin import ADDRESS, OTHER, WalletCase, coin

# From the words "abandon ... about", on m/84'/0'/0'/0/0: the first example of BIP84.
REAL_ADDRESS = 'bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu'
REAL_OTHER = 'bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4'


class AddressTests(SimpleTestCase):
    def test_locks_and_keys_belong_to_one_network(self):
        key = chain.new_key()
        parts = 'ab' * 32, key[1], chain.new_key()[1], 1000
        test = chain.lock_address(chain.lock_script(*parts))
        with using_network_mode('mainnet'):
            real = chain.lock_address(chain.lock_script(*parts))
            self.assertTrue(real.startswith('e'))
            self.assertTrue(chain.is_lock_address(real))
            self.assertFalse(chain.is_lock_address(test))
            self.assertEqual(len(bytes.fromhex(chain.new_key()[0])), 32)
        self.assertTrue(chain.is_lock_address(test))
        self.assertFalse(chain.is_lock_address(real))

    def test_real_addresses(self):
        for address, script in (
            (REAL_OTHER, '0014751e76e8199196d454941c45d1b3a323f1433bd6'),
            ('1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2', '76a91477bff20c60e522dfaa3350c39b030a5d004e839a88ac'),
            ('3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy', 'a914b472a266d0bd89c13706a4132ccfb16f7c3b9fcb87'),
        ):
            self.assertEqual(bitcoin.output_script(address, 'mainnet').hex(), script)
        for address in (OTHER, ADDRESS, 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn', '2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc'):
            with self.subTest(address), self.assertRaises(LightningError):
                bitcoin.output_script(address, 'mainnet')

    def test_larger_payments_wait_for_more_blocks(self):
        needed = [chain.confirmations_needed(sats) for sats in (1, 100_000, 100_001, 1_000_000, 1_000_001)]
        self.assertEqual(needed, [3, 3, 10, 10, 30])
        # Even then there is time to collect.
        self.assertLess(needed[-1] + buyer.MIN_BLOCKS_TO_COLLECT, seller.MIN_BLOCKS_TO_LOCK)


class FeeRateTests(SimpleTestCase):
    def rate(self, **answer):
        node = lnd.LndClient('https://127.0.0.1:2', 'cd' * 30, '', True)
        with patch.object(lnd.LndClient, '_call', return_value=answer):
            return node.fee_rate(6)

    def test_rounded_up_to_whole_sats_per_byte(self):
        self.assertEqual(self.rate(sat_per_kw='2500', min_relay_fee_sat_per_kw='253'), 10)
        self.assertEqual(self.rate(sat_per_kw='2501', min_relay_fee_sat_per_kw='253'), 11)

    def test_a_node_that_never_reached_its_source_is_not_believed(self):
        # What LND 0.21.8 answers then, seen on a real one.
        with self.assertRaisesRegex(LightningError, 'does not know the network fees yet'):
            self.rate(sat_per_kw='253', min_relay_fee_sat_per_kw='0')
        for answer in ({}, {'sat_per_kw': '0'}, {'sat_per_kw': 'x'}):
            with self.assertRaises(LightningError):
                self.rate(**answer)


@override_settings(LIGHTNING_MAINNET_LND_URL='https://127.0.0.1:2', LIGHTNING_MAINNET_LND_WALLET_MACAROON='cd' * 30)
class RealWalletTests(WalletCase):
    def setUp(self):
        super().setUp()
        mode = using_network_mode('mainnet')
        mode.__enter__()
        self.addCleanup(mode.__exit__, None, None, None)
        self.node.network, self.node.rate = 'mainnet', 7
        self.node.fee_rate = lambda blocks: self.node.rate

    def test_each_network_has_its_own_address(self):
        self.assertEqual(bitcoin.overview(self.anna).address, REAL_ADDRESS)
        self.node.network = 'signet'
        with self.assertRaisesRegex(LightningError, 'uses test bitcoin'):
            bitcoin.overview(self.anna)
        with using_network_mode('testnet'):
            self.assertEqual(bitcoin.overview(self.anna).address, ADDRESS)
        self.assertEqual(
            set(BitcoinAddress.objects.values_list('network_mode', 'address')),
            {('mainnet', REAL_ADDRESS), ('testnet', ADDRESS)},
        )

    def test_the_fee_is_the_one_the_network_asks(self):
        self.node.found = [coin(100_000)]
        self.assertEqual(bitcoin.current_fee_rate(), 7)
        _txid, arrives = bitcoin.send(self.anna, REAL_OTHER, None)
        self.assertEqual(arrives, 100_000 - 7 * (11 + 68 + 31))

    def test_no_more_than_the_fee_they_saw(self):
        with self.assertRaisesRegex(LightningError, 'gone up to 7'):
            bitcoin.send(self.anna, REAL_OTHER, 1000, agreed_rate=6)
        self.node.rate = bitcoin.HIGHEST_FEE_RATE + 1
        with self.assertRaisesRegex(LightningError, 'unusually high'):
            bitcoin.send(self.anna, REAL_OTHER, 1000)
        self.assertEqual(self.node.sent, [])

    def test_test_addresses_and_the_emergency_switch(self):
        with self.assertRaisesRegex(LightningError, 'not a Bitcoin address'):
            bitcoin.send(self.anna, OTHER, 1000)
        with override_settings(MAINNET_BROADCAST_ENABLED=False):
            with self.assertRaisesRegex(LightningError, 'switched off'):
                bitcoin.send(self.anna, REAL_OTHER, 1000)
        self.assertEqual(self.node.sent, [])


class SettingsTests(SimpleTestCase):
    @override_settings(
        LIGHTNING_LND_URL='https://test.example', LIGHTNING_LND_MACAROON='ab' * 30, LIGHTNING_LND_CERT='',
        LIGHTNING_LND_WALLET_MACAROON='ab' * 30, LIGHTNING_LND_PAYOUT_MACAROON='ab' * 30,
        LIGHTNING_MAINNET_LND_URL='',
    )
    def test_a_test_node_is_never_used_for_real_bitcoin(self):
        self.assertTrue(lnd.can_pay_out() and bitcoin.is_available())
        with using_network_mode('mainnet'):
            self.assertFalse(lnd.can_pay_out() or bitcoin.is_available())
            self.assertIsNone(lnd.wallet_node())
            with override_settings(
                LIGHTNING_MAINNET_LND_URL='https://real.example', LIGHTNING_MAINNET_LND_WALLET_MACAROON='cd' * 30,
            ):
                node = lnd.wallet_node()
                self.assertEqual((node.host, node.macaroon), ('real.example', 'cd' * 30))

    def test_the_node_itself_says_which_bitcoin_it_uses(self):
        for site, found, words in (('mainnet', 'signet', 'test bitcoin'), ('testnet', 'mainnet', 'real bitcoin')):
            node = FakeNode()
            node.network = found
            with using_network_mode(site), self.assertRaisesRegex(LightningError, words):
                lnd.check_node(node)


class TradeTests(TradeTestCase):
    def setUp(self):
        super().setUp()
        self.node.network = 'mainnet'
        self.node.prefix = 'bc'

    def real_sale(self):
        with using_network_mode('mainnet'):
            return self.paid_sale(self.make_listing())

    def test_a_whole_sale_with_real_coins(self):
        set_site_network('mainnet')
        with using_network_mode('mainnet'):
            purchase = self.buy()
            self.assertTrue(purchase.invoice.startswith('lnbc'))
            self.assertTrue(purchase.lock_address.startswith('e'))
            self.node.pay(purchase)
        self.assertEqual({purchase.network_mode, purchase.sale.network_mode}, {'mainnet'})
        for _round in range(3):
            worker.run_once()
            self.assert_status(purchase, 'locked')
            self.chain.mine()
        worker.run_once()
        self.assert_status(purchase, 'collecting')
        self.chain.mine()
        worker.run_once()
        self.assert_status(purchase, 'completed')
        self.assert_status(purchase.sale, 'completed')

    def test_wrong_invoices_are_refused(self):
        self.node.prefix = 'tb'
        with using_network_mode('mainnet'), self.assert_refused('test bitcoin'):
            self.real_sale()
        self.node.prefix, self.node.network = 'bc', 'signet'
        with self.assert_refused('real bitcoin'):
            self.paid_sale(preimage='22' * 32)

    def test_offers_are_taken_on_their_own_network_only(self):
        listing = self.make_listing()
        order = self.make_order(listing)
        with using_network_mode('mainnet'):
            with self.assert_refused('not for sale'):
                seller.accept_order(listing, order)
            with self.assert_refused('other network'):
                buyer.buy_listing(self.ben, listing, 1)
            self.assertEqual(market.for_sale(self.ben), [])
            text = json.dumps(offers.offer_content(self.make_listing()))
        with self.assert_refused('another network'):
            offers.parse_offer(text)

    def test_open_trades_go_on_after_the_site_switched(self):
        sale, networks = self.real_sale(), []
        submit = self.chain.submit
        self.assertEqual(LightningSale.objects.get().network_mode, 'mainnet')
        with patch('Lightning.chain.submit', lambda signed: networks.append(get_active_network_mode()) or submit(signed)):
            worker.run_once()  # the site is on testnet
        self.assert_status(sale, 'locked')
        self.assertEqual(networks, ['mainnet'])

    def test_only_offers_of_the_network_of_the_site_are_shared(self):
        self.make_listing(is_shared=True)
        with using_network_mode('mainnet'):
            self.make_listing(is_shared=True)
        for network in ('testnet', 'mainnet'):
            set_site_network(network)
            cache.clear()
            self.relay.published.clear()
            worker.run_once()
            sent = [json.loads(event['content']) for event in self.relay.published if event['kind'] == 10042]
            self.assertEqual([content['network'] for content in sent], [network])

    def test_balances_are_never_added_up(self):
        for network, sats in (('mainnet', 5000), ('testnet', 700)):
            self.node.network, self.node.prefix = ('mainnet', 'bc') if network == 'mainnet' else ('signet', 'tb')
            with using_network_mode(network):
                self.paid_sale(self.make_listing(), preimage=f'{len(network):02x}{sats:062x}')
                LightningSale.objects.here().update(status='completed', is_held_by_site=True, sats=sats)
        self.assertEqual((earnings.balance(self.anna), earnings.owed()), (700, 700))
        with using_network_mode('mainnet'):
            self.assertEqual((earnings.balance(self.anna), earnings.owed()), (5000, 5000))


class NewRecordTests(TradeTestCase):
    def test_records_remember_their_network(self):
        with using_network_mode('mainnet'):
            listing = self.make_listing()
        self.assertEqual(listing.network_mode, 'mainnet')
        for model in (LightningListing, LightningSale, LightningPurchase, SharedOffer, BitcoinAddress):
            self.assertFalse(model.objects.here().exists())
