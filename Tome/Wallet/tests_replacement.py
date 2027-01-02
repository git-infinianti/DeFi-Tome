from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from DeFi.models import SwapOffer
from Listings.models import BalanceLock, LimitOrder, MarketFillSettlement, SharedMarketTrade, TradingPair
from Lightning.models import LightningListing
from Poker.models import PokerSeat, PokerTable
from User.models import EvrmoreAuthenticationAddress
from Wallet.addresses import WalletReplaced, store_wallet_address
from Wallet.asset_creation import _normalized_asset_name
from Wallet.asset_names import normalize_asset_name
from Wallet.models import AssetCreationRequest, RetiredWallet, UserWallet, WalletAddress
from Wallet.replacement import (
    NothingToMove,
    WalletBusy,
    _asset_outputs,
    move_old_wallets,
    replace_wallet,
    replacement_side_effects,
    wallet_commitments,
    wallet_predates_key_protection,
)
from Wallet.rpc import TransactionRejected, _own_unconfirmed_utxos, _select_asset_inputs
from Wallet.views import _set_stored_network_balance
from Wallet.wallet import Wallet


OLD_ENTROPY = '11' * 16


def utxo(txid, satoshis, name='EVR'):
    return {'txid': txid, 'outputIndex': 0, 'satoshis': satoshis, 'assetName': name}


def fake_node(utxos):
    """Answer like Evrmore: EVR by default, and every asset except EVR for '*'."""
    return lambda address, asset_name=None: [
        item for item in utxos.get(address, []) if (item['assetName'] == 'EVR') == (asset_name is None)
    ]


class ReplaceWalletTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('holder', password='pw')
        self.wallet = UserWallet.objects.create(
            user=self.user, name='Mine', entropy=OLD_ENTROPY, evr_liquidity_testnet=Decimal('5'),
        )
        keys = Wallet(OLD_ENTROPY, network_mode='testnet')
        self.old_address = keys.get_address(0)
        WalletAddress.objects.create(
            wallet=self.wallet, network_mode='testnet', address=self.old_address,
            wif=keys.get_wif(0), account=0, index=0,
        )

    def test_what_waits_on_the_other_network_can_be_cancelled(self):
        pair = TradingPair.objects.create(base_token='GOLD', quote_token='EVR', network_mode='mainnet')
        order = LimitOrder.objects.create(user=self.user, trading_pair=pair, side='sell', price=1, quantity=3)
        lock = BalanceLock.objects.create(user=self.user, asset_symbol='GOLD', amount=3, limit_order=order)
        offer = SwapOffer.objects.create(
            initiator=self.user, offer_token='ART#ONE', offer_amount=1, request_token='EVR', request_amount=7,
            network_mode='mainnet', expires_at=timezone.now() + timedelta(days=1),
        )
        self.assertEqual(BalanceLock.get_total_locked(self.user, 'GOLD', network_mode='mainnet'), 3)
        self.assertEqual(BalanceLock.get_total_locked(self.user, 'GOLD', network_mode='testnet'), 0)
        with self.assertRaisesMessage(WalletBusy, 'wait on Mainnet'):
            replace_wallet(self.user)
        self.client.force_login(self.user)
        url = reverse('replace_wallet')
        self.assertContains(self.client.get(url), 'Cancel what waits on Mainnet')
        with patch('Tome.rpc_client.requests.post', side_effect=AssertionError('no node is needed')):
            self.client.post(url, {'action': 'cancel_waiting', 'confirm_password': 'pw'})
        for record in (order, lock, offer):
            record.refresh_from_db()
        self.assertEqual((order.status, lock.status, offer.status), ('cancelled', 'released', 'cancelled'))
        replace_wallet(self.user)

    def test_new_keys_are_used_and_old_keys_are_kept(self):
        mainnet_address = Wallet(OLD_ENTROPY).get_address(0)
        EvrmoreAuthenticationAddress.objects.create(user=self.user, address=mainnet_address)
        EvrmoreAuthenticationAddress.objects.create(user=self.user, address='EUnrelated')

        retired = replace_wallet(self.user)

        self.wallet.refresh_from_db()
        self.assertNotEqual(self.wallet.entropy, OLD_ENTROPY)
        self.assertEqual(self.wallet.evr_liquidity_testnet, 0)
        self.assertFalse(self.wallet.addresses.exists())
        self.assertEqual(RetiredWallet.objects.get().entropy, OLD_ENTROPY)
        self.assertEqual(
            set(retired.addresses.values_list('address', flat=True)), {self.old_address, mainnet_address},
        )
        self.assertEqual(
            list(EvrmoreAuthenticationAddress.objects.values_list('address', flat=True)), ['EUnrelated'],
        )

    def test_open_offer_blocks_replacement(self):
        SwapOffer.objects.create(
            initiator=self.user, offer_token='ROOT#a', offer_amount=1, request_token='EVR',
            request_amount=1, expires_at=timezone.now() + timedelta(days=1),
        )
        with self.assertRaises(WalletBusy):
            replace_wallet(self.user)
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.entropy, OLD_ENTROPY)

    def test_bitcoin_listings_on_both_networks_can_be_ended_from_wallet_page(self):
        other = User.objects.create_user('other')
        listings = []
        for i, (seller, network) in enumerate((
            (self.user, 'testnet'), (self.user, 'mainnet'), (other, 'mainnet'),
        )):
            listings.append(LightningListing.objects.create(
                seller=seller, network_mode=network, asset_name='GOLD', price_sats=10,
                offer_id=str(i), refund_key='a', nostr_key='b',
            ))
        with self.assertRaisesMessage(WalletBusy, 'End what you have for sale for bitcoin.'):
            replace_wallet(self.user)
        self.client.force_login(self.user)
        url = reverse('replace_wallet')
        self.assertContains(self.client.get(url), 'End my bitcoin listings')
        self.client.post(url, {'action': 'end_bitcoin_listings', 'confirm_password': 'wrong'})
        self.assertEqual(LightningListing.objects.filter(status=LightningListing.STATUS_ACTIVE).count(), 3)
        with patch('Tome.rpc_client.requests.post', side_effect=AssertionError('no node is needed')):
            self.client.post(url, {'action': 'end_bitcoin_listings', 'confirm_password': 'pw'})
        for listing in listings:
            listing.refresh_from_db()
        self.assertEqual([listing.status for listing in listings], [
            LightningListing.STATUS_ENDED, LightningListing.STATUS_ENDED, LightningListing.STATUS_ACTIVE,
        ])
        replace_wallet(self.user)

    def test_pending_refund_to_retained_address_allows_explicit_replacement(self):
        table = PokerTable.objects.create(
            host=self.user, name='Old table', network_mode='testnet', entry_evr=1,
            status=PokerTable.STATUS_CANCELLED,
        )
        seat = PokerSeat.objects.create(
            table=table, player=self.user, position=0, entry_address=self.old_address,
            entry_status=PokerSeat.ENTRY_CHECK, left_at=timezone.now(),
        )
        self.assertEqual(wallet_commitments(self.user, allow_old_receipts=True), [])
        self.assertTrue(any('old wallet' in warning for warning in replacement_side_effects(self.user)))
        with self.assertRaisesMessage(WalletBusy, 'Wait for your poker refund or prize to arrive.'):
            replace_wallet(self.user)
        self.client.force_login(self.user)
        url = reverse('replace_wallet')
        self.assertContains(self.client.get(url), 'confirm_old_receipts')
        self.client.post(url, {'action': 'replace', 'confirm_password': 'pw'})
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.entropy, OLD_ENTROPY)
        self.client.post(url, {'action': 'replace', 'confirm_password': 'pw', 'confirm_old_receipts': '1'})
        retired = RetiredWallet.objects.get(user=self.user)
        self.assertTrue(retired.addresses.filter(network_mode='testnet', address=self.old_address).exists())
        seat.refresh_from_db()
        self.assertEqual((seat.entry_status, seat.entry_address), (PokerSeat.ENTRY_CHECK, self.old_address))
        # Even another replacement keeps access to the original incoming payment.
        self.assertEqual(wallet_commitments(self.user, allow_old_receipts=True), [])
        replace_wallet(self.user, allow_old_receipts=True)

    def test_pending_prize_to_retained_address_requires_explicit_replacement(self):
        table = PokerTable.objects.create(
            host=self.user, name='Old game', network_mode='mainnet', entry_evr=1,
            status=PokerTable.STATUS_FINISHED, winner=self.user, prize_status=PokerTable.PRIZE_DUE,
        )
        address = Wallet(OLD_ENTROPY, network_mode='mainnet').get_address(0)
        PokerSeat.objects.create(
            table=table, player=self.user, position=0, entry_address=address, entry_status=PokerSeat.ENTRY_CONFIRMED,
        )
        with self.assertRaisesMessage(WalletBusy, 'Wait for your poker refund or prize to arrive.'):
            replace_wallet(self.user)
        retired = replace_wallet(self.user, allow_old_receipts=True)
        self.assertTrue(retired.addresses.filter(network_mode='mainnet', address=address).exists())
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_DUE)

    def test_finished_games_and_paid_refunds_do_not_block_replacement(self):
        cancelled = PokerTable.objects.create(
            host=self.user, name='Cancelled', network_mode='testnet', entry_evr=1,
            status=PokerTable.STATUS_CANCELLED,
        )
        PokerSeat.objects.create(
            table=cancelled, player=self.user, position=0, entry_address=self.old_address,
            entry_status=PokerSeat.ENTRY_REFUNDED, left_at=timezone.now(),
        )
        completed = PokerTable.objects.create(
            host=self.user, name='Completed', network_mode='testnet', entry_evr=1,
            status=PokerTable.STATUS_FINISHED, winner=self.user, prize_status=PokerTable.PRIZE_PAID,
        )
        PokerSeat.objects.create(
            table=completed, player=self.user, position=0, entry_address=self.old_address,
            entry_status=PokerSeat.ENTRY_CONFIRMED,
        )
        self.assertEqual(wallet_commitments(self.user), [])
        self.assertFalse(replacement_side_effects(self.user))
        replace_wallet(self.user)

    def test_unrecoverable_refund_and_active_paid_game_still_protect_wallet(self):
        table = PokerTable.objects.create(
            host=self.user, name='Old table', network_mode='mainnet', entry_evr=1,
            status=PokerTable.STATUS_CANCELLED,
        )
        seat = PokerSeat.objects.create(
            table=table, player=self.user, position=0, entry_address=self.old_address,
            entry_status=PokerSeat.ENTRY_REFUND_DUE, left_at=timezone.now(),
        )
        with self.assertRaisesMessage(WalletBusy, 'Wait for your poker refund or prize to arrive.'):
            replace_wallet(self.user, allow_old_receipts=True)
        table.network_mode = 'testnet'
        table.status = PokerTable.STATUS_PLAYING
        table.save()
        seat.left_at = None
        seat.entry_status = PokerSeat.ENTRY_CONFIRMED
        seat.save()
        with self.assertRaisesMessage(WalletBusy, 'Finish or leave your paid poker games.'):
            replace_wallet(self.user, allow_old_receipts=True)

    def test_a_trade_with_another_site_blocks_replacement_until_it_is_answered(self):
        trade = SharedMarketTrade.objects.create(
            user=self.user, site='ab' * 32, order_id='1', network_mode='testnet', base_token='GOLD', quote_token='EVR',
            side='buy', price=1, quantity=1, maker_address='other', address=self.old_address, half='aa',
        )
        with self.assertRaisesMessage(WalletBusy, 'Wait for your trades in progress to finish.'):
            replace_wallet(self.user)
        trade.status = 'unanswered'
        trade.save()
        fill = MarketFillSettlement.objects.create(
            trading_pair=TradingPair.objects.create(base_token='GOLD', quote_token='EVR'),
            buyer=None, seller=self.user, price=1, quantity=1, status='uncertain',
        )
        with self.assertRaisesMessage(WalletBusy, 'Wait for your trades in progress to finish.'):
            replace_wallet(self.user)
        fill.status = 'settled'
        fill.save()
        replace_wallet(self.user)

    def test_a_slow_balance_refresh_cannot_restore_the_old_keys(self):
        stale = UserWallet.objects.get(pk=self.wallet.pk)
        replace_wallet(self.user)

        _set_stored_network_balance(stale, Decimal('5'))
        with self.assertRaises(WalletReplaced):
            store_wallet_address(stale, 'testnet')

        self.wallet.refresh_from_db()
        self.assertNotEqual(self.wallet.entropy, OLD_ENTROPY)
        self.assertEqual(self.wallet.evr_liquidity_testnet, 0)
        self.assertFalse(self.wallet.addresses.exists())

    def test_a_wrong_stored_key_is_replaced_by_the_right_one(self):
        keys = Wallet(OLD_ENTROPY, network_mode='testnet')
        self.wallet.addresses.update(wif=keys.get_wif(3))
        retired = replace_wallet(self.user)
        self.assertEqual(retired.addresses.get(address=self.old_address).wif, keys.get_wif(0))

    def test_admin_cannot_hand_a_wallet_to_someone_else(self):
        retired = replace_wallet(self.user)
        admin = User.objects.create_superuser('root', password='pw')
        self.client.force_login(admin)
        for name, record in (('userwallet', self.wallet), ('retiredwallet', retired)):
            response = self.client.post(
                reverse(f'admin:Wallet_{name}_change', args=[record.pk]), {'user': admin.pk, 'name': 'x'},
            )
            self.assertEqual(response.status_code, 403)

    def test_only_wallets_from_before_the_key_fix_are_flagged(self):
        self.assertFalse(wallet_predates_key_protection(self.wallet))
        self.wallet.created_at = timezone.now() - timedelta(days=30)
        self.assertTrue(wallet_predates_key_protection(self.wallet))

    @patch('Wallet.replacement._mempool_spent_outpoints', return_value=set())
    @patch('Wallet.replacement._get_address_utxos')
    def test_page_replaces_with_the_password_and_lists_what_is_left(self, mock_utxos, _spent):
        mock_utxos.side_effect = fake_node(
            {self.old_address: [utxo('a', 3 * 10 ** 8), utxo('b', 10 ** 8, 'ROOT#gold')]}
        )
        self.client.force_login(self.user)
        url = reverse('replace_wallet')
        self.client.post(url, {'action': 'replace'})
        self.assertFalse(RetiredWallet.objects.exists())

        page = self.client.post(url, {'action': 'replace', 'confirm_password': 'pw'}, follow=True)
        self.assertTrue(RetiredWallet.objects.exists())
        self.assertContains(page, '3 EVR')
        self.assertContains(page, 'gold')

    def move(self, utxos, accept=lambda outputs: True):
        """Run a move against a fake node; return (result, outputs that were sent)."""
        replace_wallet(self.user)
        sent = []

        def preflight(outputs):
            if not accept(outputs):
                raise TransactionRejected('refused', reason='refused')

        with (
            patch('Wallet.replacement._mempool_spent_outpoints', return_value=set()),
            patch('Wallet.replacement._get_address_utxos', side_effect=fake_node(utxos)),
            patch('Wallet.replacement._resolve_fee_satoshis', return_value=1000),
            patch('Wallet.replacement._estimate_signed_tx_size_bytes', return_value=1),
            patch('Wallet.replacement.create_raw_transaction', side_effect=lambda inputs, outputs: outputs),
            patch('Wallet.replacement.sign_raw_transaction', side_effect=lambda raw, wif_keys: raw),
            patch('Wallet.replacement.test_mempool_accept_signed_transaction', side_effect=preflight),
            patch('Wallet.replacement.submit_signed_transaction',
                  side_effect=lambda signed: sent.append(signed) or 'txid'),
        ):
            result = move_old_wallets(self.user, 'testnet', 'ENew', 'new-wif')
        return result, sent[0]

    def test_everything_moves_in_one_transaction(self):
        result, outputs = self.move({self.old_address: [
            utxo('a', 10 ** 8), utxo('b', 10 ** 8, 'ROOT#gold'), utxo('c', 250 * 10 ** 6, 'COIN'),
        ]})
        self.assertEqual(result, ('txid', []))
        self.assertCountEqual(outputs, [
            {'ENew': {'transfer': {'ROOT#gold': 1.0}}},
            {'ENew': {'transfer': {'COIN': 2.5}}},
            {'ENew': '0.99999000'},
        ])

    def test_new_wallet_pays_the_fee_when_the_old_one_has_no_coins(self):
        _result, outputs = self.move({
            self.old_address: [utxo('b', 10 ** 8, 'ROOT#gold')], 'ENew': [utxo('n', 5000 + 1000)],
        })
        self.assertIn({'ENew': '0.00005000'}, outputs)

    def test_one_refused_asset_does_not_hold_back_the_rest(self):
        result, outputs = self.move(
            {self.old_address: [utxo('a', 10 ** 8), utxo('b', 10 ** 8, '$LOCKED'), utxo('c', 10 ** 8, 'COIN')]},
            accept=lambda outputs: '$LOCKED' not in str(outputs),
        )
        self.assertEqual(result, ('txid', ['$LOCKED']))
        self.assertNotIn('$LOCKED', str(outputs))
        self.assertIn('COIN', str(outputs))

    def test_coins_worth_less_than_their_fee_stay_behind(self):
        _result, outputs = self.move({self.old_address: [utxo('a', 10 ** 8), utxo('dust', 900)]})
        self.assertEqual(outputs, [{'ENew': '0.99999000'}])

    def test_empty_old_wallet_says_so(self):
        with self.assertRaises(NothingToMove):
            self.move({})

    def test_large_amounts_keep_every_decimal(self):
        total = 12_345_678_901 * 10 ** 8 + 12_345_678
        outputs = _asset_outputs('ENew', 'COIN', [utxo('a', total, 'COIN')])
        amounts = [Decimal(repr(output['ENew']['transfer']['COIN'])) for output in outputs]
        self.assertEqual(sum(amounts) * 10 ** 8, total)


class AssetNameTests(SimpleTestCase):
    def test_only_the_tag_keeps_its_case(self):
        for given, expected in {
            'root#Gold.one': 'ROOT#Gold.one', 'root/sub#a': 'ROOT/SUB#a', 'root~Chat': 'ROOT~Chat',
            ' evr ': 'EVR', '#kyc/#eu': '#KYC/#EU', '$bond': '$BOND', 'root!': 'ROOT!', None: '',
        }.items():
            self.assertEqual(normalize_asset_name(given), expected)

    def test_unique_names_with_lower_case_tags_can_be_created(self):
        kind = AssetCreationRequest.KIND_UNIQUE
        self.assertEqual(_normalized_asset_name(kind, 'root#gold-1'), 'ROOT#gold-1')
        with self.assertRaises(ValueError):
            _normalized_asset_name(kind, 'ROOT#gold bar')

    @patch('Wallet.rpc._mempool_spent_outpoints', return_value=set())
    @patch('Wallet.rpc._get_address_utxos')
    def test_tags_that_differ_only_in_case_are_different_assets(self, mock_utxos, _spent):
        mock_utxos.return_value = [utxo('upper', 10 ** 8, 'ROOT#GOLD'), utxo('lower', 10 ** 8, 'ROOT#gold')]
        inputs, _quantity, _satoshis = _select_asset_inputs('EAddress', 'ROOT#gold', 1)
        self.assertEqual([item['txid'] for item in inputs], ['lower'])


class UnconfirmedChangeTests(SimpleTestCase):
    @patch('Wallet.rpc.RPC')
    def test_only_change_from_own_transactions_is_reused(self, mock_rpc):
        mock_rpc.getaddressmempool.return_value = [
            {'assetName': 'EVR', 'txid': 'own', 'index': 0, 'satoshis': -500, 'prevtxid': 'x', 'prevout': 0},
            # This is how Evrmore 1.1 reports a new asset output.
            {'assetName': 'ROOT~SWAPS', 'txid': 'own', 'index': 0, 'satoshis': -10 ** 8,
             'prevtxid': '0' * 64, 'prevout': 0},
            {'assetName': 'EVR', 'txid': 'own', 'index': 1, 'satoshis': 400},
            {'assetName': 'EVR', 'txid': 'stranger', 'index': 0, 'satoshis': 900},
        ]
        self.assertEqual(
            [(item['outputIndex'], item['assetName'], item['satoshis']) for item in _own_unconfirmed_utxos('EA')],
            [(0, 'ROOT~SWAPS', 10 ** 8), (1, 'EVR', 400)],
        )
