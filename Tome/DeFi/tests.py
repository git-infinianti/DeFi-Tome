from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from django.contrib.auth.models import User
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from DeFi.cleanup import purge_expired_swap_offers
from User.testing import confirm_password_recently
from Wallet.models import TrackedAsset
from Wallet.models import UserWallet, WalletAddress
from API.channel_event_protocol import add_payload_checksum
from API.models import (
    AtomicSwapTransferMessage,
    ChannelConsumer,
    ChannelEvent,
    ChannelEventApplication,
    ChannelReconciliationIssue,
    ChannelSubscription,
    DexMarketEventMessage,
    MessageChannelPolicy,
)
from API.channel_console_lib import DEFAULT_ALLOWED_STAGES
from DeFi.message_channels import record_atomic_swap_stage_event, record_market_stage_event
from DeFi.channel_reconciliation import reconcile_atomic_swap_subscription
from Listings.models import LimitOrder, TradingPair
from Wallet.rpc import BroadcastUncertain, InsufficientFeeBalance, signed_transaction_id
from .models import (
    P2PSwapTransaction,
    SwapEscrow,
    SwapFundingLock,
    SwapOffer,
)

SIGNED_TX = '0200000001' + '11' * 60
SIGNED_TXID = signed_transaction_id(SIGNED_TX)


class AtomicSwapAcceptanceTestCase(TestCase):
    def setUp(self):
        from DeFi.cleanup import purge_expired_swap_offers
        self.seller = User.objects.create_user(username='seller', password='testpass123')
        self.buyer = User.objects.create_user(username='buyer', password='testpass123')
        self.swap_offer = SwapOffer.objects.create(
            initiator=self.seller,
            offer_token='COLLECTIBLE#1',
            offer_amount=Decimal('1'),
            request_token='EVR',
            request_amount=Decimal('2'),
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.channel_policy = MessageChannelPolicy.objects.create(
            channel_key='tome0808_swapflow',
            channel_name='SYSTEM~SWAPS',
            network_mode='testnet',
            version=5,
            status='active',
            owner_account=self.seller,
            manager_account=self.seller,
            allowed_stages=list(DEFAULT_ALLOWED_STAGES),
            chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
        )
        self.record_event_patcher = patch('DeFi.views.record_atomic_swap_stage_event')
        self.mock_view_record_event = self.record_event_patcher.start()
        self.mock_view_record_event.return_value.status = 'broadcasted'
        self.addCleanup(self.record_event_patcher.stop)
        fees_patcher = patch('DeFi.views._require_swap_fees')
        self.mock_require_swap_fees = fees_patcher.start()
        self.addCleanup(fees_patcher.stop)
        self.client = Client()

    def test_swap_offer_has_a_stable_reconciliation_identifier(self):
        duplicate_offer = SwapOffer.objects.create(
            initiator=self.seller,
            offer_token='COLLECTIBLE#2',
            offer_amount=Decimal('1'),
            request_token='EVR',
            request_amount=Decimal('3'),
            expires_at=timezone.now() + timedelta(days=1),
        )

        self.assertIsNotNone(self.swap_offer.reconciliation_id)
        self.assertNotEqual(self.swap_offer.reconciliation_id, duplicate_offer.reconciliation_id)

    @patch('DeFi.message_channels.create_and_send_transfer_with_message_transaction')
    @patch('DeFi.message_channels.KuboAPIUploader.upload_bytes')
    @patch('DeFi.message_channels.RPC.listassetbalancesbyaddress')
    def test_stage_event_broadcasts_raw_message_and_records_txid(
        self,
        mock_balances,
        mock_upload,
        mock_raw_message,
    ):
        manager_wallet = UserWallet.objects.create(
            user=self.seller,
            entropy='manager-entropy',
            passphrase='',
        )
        WalletAddress.objects.create(
            wallet=manager_wallet,
            network_mode='testnet',
            address='EChannelAddress',
            wif='L1ChannelWif',
            account=0,
            index=0,
            is_change=False,
        )
        self.channel_policy.channel_name = 'ROOT~SWAPS'
        self.channel_policy.save(update_fields=['channel_name', 'updated_at'])
        mock_balances.return_value = {'ROOT~SWAPS': 1}
        mock_upload.return_value = SimpleNamespace(cid='QmSwapPayload')
        mock_raw_message.return_value = {'txid': 'raw-message-txid'}

        message = record_atomic_swap_stage_event(
            self.swap_offer,
            stage='offer_created',
            actor_user=self.seller,
        )

        self.assertEqual(message.status, 'broadcasted')
        self.assertEqual(message.broadcast_result, 'raw-message-txid')
        self.assertEqual(message.payload_ipfs_cid, 'QmSwapPayload')
        mock_raw_message.assert_called_once_with(
            from_address='EChannelAddress',
            to_address='EChannelAddress',
            asset_name='ROOT~SWAPS',
            asset_quantity=Decimal('1'),
            message='QmSwapPayload',
            expire_time=0,
            wif_keys=['L1ChannelWif', 'L1ChannelWif'],
            fee_address='EChannelAddress',
        )

    @patch('DeFi.message_channels.create_and_send_transfer_with_message_transaction')
    @patch('DeFi.message_channels.KuboAPIUploader.upload_bytes', return_value=SimpleNamespace(cid='QmSwapPayload'))
    @patch('DeFi.message_channels._get_channel_signer', return_value=('EChannelAddress', 'L1ChannelWif'))
    def test_the_person_acting_pays_to_publish_a_swap_step(self, _mock_signer, _mock_upload, mock_raw_message):
        wallet = UserWallet.objects.create(user=self.buyer, entropy='buyer-entropy', passphrase='')
        WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='EBuyerAddress', wif='L1BuyerWif',
            account=0, index=0, is_change=False,
        )
        mock_raw_message.return_value = {'txid': 'raw-message-txid'}

        for people in ({'actor_user': self.buyer}, {'actor_user': self.seller, 'payer': self.buyer}):
            message = record_atomic_swap_stage_event(
                self.swap_offer, stage='offer_created', **people,
            )
            self.assertEqual(message.status, 'broadcasted')
            self.assertEqual(mock_raw_message.call_args.kwargs['fee_address'], 'EBuyerAddress')
            self.assertEqual(mock_raw_message.call_args.kwargs['wif_keys'], ['L1ChannelWif', 'L1BuyerWif'])

        # The channel address never steps in when nobody is there to pay.
        mock_raw_message.reset_mock()
        message = record_atomic_swap_stage_event(self.swap_offer, stage='offer_created')
        self.assertEqual(message.status, 'failed')
        mock_raw_message.assert_not_called()

    def test_a_buyer_without_evr_for_the_fees_is_told_before_anything_happens(self):
        self.mock_require_swap_fees.side_effect = InsufficientFeeBalance('You need about 2.03 EVR')
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)
        with patch('DeFi.views._get_available_token_amount', return_value=Decimal('100')):
            response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]), follow=True)
        self.assertContains(response, 'You need about 2.03 EVR')
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'pending')
        self.assertFalse(SwapFundingLock.objects.exists())
        self.mock_view_record_event.assert_not_called()

    def test_public_records_name_people_by_wallet_address(self):
        for user, address in ((self.seller, 'ESellerAddress'), (self.buyer, 'EBuyerAddress')):
            wallet = UserWallet.objects.create(user=user, entropy=f'{user.username}-entropy', passphrase='')
            # Only the address of the network of the swap may be named.
            for network, prefix in (('testnet', ''), ('mainnet', 'Main')):
                WalletAddress.objects.create(
                    wallet=wallet, network_mode=network, address=f'{prefix}{address}', wif='',
                    account=0, index=0, is_change=False,
                )
        self.swap_offer.counterparty = self.buyer
        swap = record_atomic_swap_stage_event(
            self.swap_offer, stage='offer_created', actor_user=self.seller, should_broadcast=False,
        )
        pair = TradingPair.objects.create(base_token='TOKEN', quote_token='EVR', network_mode='testnet')
        with patch('DeFi.message_channels._broadcast_channel_message', side_effect=lambda message, *_: message):
            market = record_market_stage_event(pair, 'market_created', self.buyer)[0]

        self.assertEqual(swap.payload['details']['actor'], 'ESellerAddress')
        self.assertEqual(swap.payload['details']['participants'], {
            'initiator_address': 'ESellerAddress', 'counterparty_address': 'EBuyerAddress',
        })
        self.assertEqual(market.payload['details']['actor'], 'EBuyerAddress')
        for message in (swap, market):
            self.assertNotIn('seller', str(message.payload))
            self.assertNotIn('buyer', str(message.payload))

    def test_someone_without_a_wallet_is_not_named_at_all(self):
        message = record_atomic_swap_stage_event(
            self.swap_offer, stage='offer_created', actor_user=self.seller, should_broadcast=False,
        )
        self.assertEqual(message.payload['details']['actor'], '')
        self.assertNotIn('seller', str(message.payload))

    @patch('DeFi.message_channels.create_and_send_transfer_with_message_transaction')
    def test_explicit_dry_run_records_stage_without_broadcast(self, mock_raw_message):
        message = record_atomic_swap_stage_event(
            self.swap_offer,
            stage='offer_created',
            actor_user=self.seller,
            should_broadcast=False,
        )

        self.assertEqual(message.status, 'recorded')
        self.assertTrue(AtomicSwapTransferMessage.objects.filter(pk=message.pk).exists())
        mock_raw_message.assert_not_called()

    @patch('DeFi.message_channels.create_and_send_transfer_with_message_transaction')
    @patch('DeFi.message_channels.KuboAPIUploader.upload_bytes')
    @patch('DeFi.message_channels.RPC.listassetbalancesbyaddress')
    def test_market_order_event_broadcasts_to_eligible_console(
        self,
        mock_balances,
        mock_upload,
        mock_raw_message,
    ):
        manager_wallet = UserWallet.objects.create(
            user=self.seller,
            entropy='market-manager-entropy',
            passphrase='',
        )
        WalletAddress.objects.create(
            wallet=manager_wallet,
            network_mode='testnet',
            address='EMarketChannelAddress',
            wif='L1MarketChannelWif',
            account=0,
            index=0,
            is_change=False,
        )
        self.channel_policy.channel_name = 'ROOT~MARKETS'
        self.channel_policy.allowed_stages = list(DEFAULT_ALLOWED_STAGES)
        self.channel_policy.save(update_fields=['channel_name', 'allowed_stages', 'updated_at'])
        pair = TradingPair.objects.create(base_token='TOKEN', quote_token='EVR', network_mode='testnet')
        order = LimitOrder.objects.create(
            user=self.seller,
            trading_pair=pair,
            side='sell',
            price=Decimal('2'),
            quantity=Decimal('3'),
        )
        mock_balances.return_value = {'ROOT~MARKETS': 1}
        mock_upload.return_value = SimpleNamespace(cid='QmMarketPayload')
        mock_raw_message.return_value = {'txid': 'raw-market-message-txid'}

        event = record_market_stage_event(pair, 'order_created', self.seller, order=order)[0]

        self.assertEqual(event.policy, self.channel_policy)
        self.assertEqual(event.status, 'broadcasted')
        self.assertEqual(event.payload['event_type'], 'dex_market_event')
        self.assertEqual(event.payload['details']['order']['id'], order.id)
        self.assertEqual(event.payload['aggregate_type'], 'dex_order')
        self.assertIn('payload_checksum', event.payload)
        self.assertTrue(DexMarketEventMessage.objects.filter(pk=event.pk).exists())
        mock_raw_message.assert_called_once_with(
            from_address='EMarketChannelAddress',
            to_address='EMarketChannelAddress',
            asset_name='ROOT~MARKETS',
            asset_quantity=Decimal('1'),
            message='QmMarketPayload',
            expire_time=0,
            wif_keys=['L1MarketChannelWif', 'L1MarketChannelWif'],
            fee_address='EMarketChannelAddress',
        )

    @patch('DeFi.views.submit_signed_transaction', return_value='chain-transaction-id')
    @patch('DeFi.views.sign_raw_transaction', return_value=SIGNED_TX)
    @patch('DeFi.views._get_available_token_amount', side_effect=[Decimal('1'), Decimal('2')])
    @patch('DeFi.views.create_raw_atomic_asset_evr_swap_transaction', return_value={'raw_tx': 'raw-swap'})
    @patch('DeFi.views._derive_user_wif_for_address', side_effect=['seller-wif', 'buyer-wif'])
    @patch('DeFi.views._get_user_primary_address', side_effect=['seller-address', 'buyer-address'])
    def test_acceptance_records_only_a_broadcast_transaction(
        self,
        mock_primary_address,
        mock_derive_wif,
        mock_create_raw_swap,
        mock_available,
        mock_sign,
        mock_broadcast,
    ):
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)

        response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('my_swap_history'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'completed')
        self.assertEqual(self.swap_offer.settlement_txid, 'chain-transaction-id')
        self.assertEqual(self.swap_offer.settlement_temp_txid, SIGNED_TXID)
        self.assertEqual(P2PSwapTransaction.objects.get().tx_hash, 'chain-transaction-id')
        self.assertEqual(SwapFundingLock.objects.filter(swap_offer=self.swap_offer, status='consumed').count(), 2)
        self.assertEqual(SwapFundingLock.objects.filter(swap_offer=self.swap_offer, status='locked').count(), 0)
        self.assertFalse(SwapEscrow.objects.filter(swap_offer=self.swap_offer).exists())
        mock_create_raw_swap.assert_called_once_with(
            seller_address='seller-address',
            buyer_address='buyer-address',
            asset_name='COLLECTIBLE#1',
            asset_quantity=Decimal('1'),
            payment_evr=Decimal('2'),
        )
        mock_sign.assert_called_once_with('raw-swap', wif_keys=['seller-wif', 'buyer-wif'])
        mock_broadcast.assert_called_once_with(SIGNED_TX)
        self.assertEqual(self.swap_offer.settlement_signed_tx, '')

    @patch('DeFi.views.submit_signed_transaction', side_effect=BroadcastUncertain('network timeout', SIGNED_TXID))
    @patch('DeFi.views.sign_raw_transaction', return_value=SIGNED_TX)
    @patch('DeFi.views._get_available_token_amount', side_effect=[Decimal('1'), Decimal('2')])
    @patch('DeFi.views.create_raw_atomic_asset_evr_swap_transaction', return_value={'raw_tx': 'raw-swap'})
    @patch('DeFi.views._derive_user_wif_for_address', side_effect=['seller-wif', 'buyer-wif'])
    @patch('DeFi.views._get_user_primary_address', side_effect=['seller-address', 'buyer-address'])
    def test_broadcast_failure_requires_reconciliation(
        self,
        mock_primary_address,
        mock_derive_wif,
        mock_create_raw_swap,
        mock_available,
        mock_sign,
        mock_broadcast,
    ):
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)

        response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('available_swap_offers'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'settling')
        self.assertEqual(self.swap_offer.settlement_temp_txid, SIGNED_TXID)
        self.assertIn('reconciliation', self.swap_offer.settlement_error)
        self.assertEqual(SwapFundingLock.objects.filter(swap_offer=self.swap_offer, status='locked').count(), 2)
        self.assertFalse(P2PSwapTransaction.objects.filter(swap_offer=self.swap_offer).exists())

    @patch('DeFi.views._get_available_token_amount', side_effect=[Decimal('1'), Decimal('0')])
    def test_unfunded_counterparty_is_blocked_before_settlement(self, mock_available):
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)

        response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('available_swap_offers'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'pending')
        self.assertEqual(SwapFundingLock.objects.filter(swap_offer=self.swap_offer).count(), 0)

    @patch('DeFi.views.create_raw_atomic_asset_evr_swap_transaction')
    @patch('DeFi.views._get_available_token_amount', side_effect=[Decimal('1'), Decimal('2')])
    def test_channel_publish_failure_stops_settlement_before_raw_construction(
        self,
        _mock_available,
        mock_create_raw_swap,
    ):
        self.mock_view_record_event.return_value.status = 'failed'
        self.mock_view_record_event.return_value.error_message = 'Messaging channel is not postable.'
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)

        response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('available_swap_offers'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'pending')
        self.assertEqual(self.swap_offer.settlement_error, 'Messaging channel is not postable.')
        self.assertFalse(SwapFundingLock.objects.filter(swap_offer=self.swap_offer).exists())
        mock_create_raw_swap.assert_not_called()

    def test_creator_manual_remove_releases_existing_funding_locks(self):
        self.swap_offer.status = 'settling'
        self.swap_offer.save(update_fields=['status', 'updated_at'])
        SwapFundingLock.objects.create(
            swap_offer=self.swap_offer,
            user=self.seller,
            token_symbol=self.swap_offer.offer_token,
            amount=self.swap_offer.offer_amount,
            status='locked',
        )
        SwapFundingLock.objects.create(
            swap_offer=self.swap_offer,
            user=self.buyer,
            token_symbol='EVR',
            amount=self.swap_offer.request_amount,
            status='locked',
        )

        self.client.login(username='seller', password='testpass123')
        confirm_password_recently(self.client)
        response = self.client.post(reverse('cancel_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('my_swap_offers'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'cancelled')
        self.assertEqual(SwapFundingLock.objects.filter(swap_offer=self.swap_offer, status='locked').count(), 0)
        self.assertEqual(SwapFundingLock.objects.filter(swap_offer=self.swap_offer, status='released').count(), 2)

    def test_expired_swap_offer_is_purged_and_locks_released(self):
        self.swap_offer.expires_at = timezone.now() - timedelta(minutes=1)
        self.swap_offer.save(update_fields=['expires_at', 'updated_at'])
        SwapFundingLock.objects.create(
            swap_offer=self.swap_offer,
            user=self.seller,
            token_symbol=self.swap_offer.offer_token,
            amount=self.swap_offer.offer_amount,
            status='locked',
        )

        purged = purge_expired_swap_offers(network_mode='testnet')

        self.assertEqual(purged, 1)
        self.assertFalse(SwapOffer.objects.filter(id=self.swap_offer.id).exists())
        self.assertFalse(SwapFundingLock.objects.filter(swap_offer_id=self.swap_offer.id).exists())

    @patch('DeFi.views.submit_signed_transaction', return_value='asset-asset-chain-txid')
    @patch('DeFi.views.sign_raw_transaction', return_value=SIGNED_TX)
    @patch('DeFi.views._get_available_token_amount', side_effect=[Decimal('1'), Decimal('6')])
    @patch('DeFi.views.create_raw_atomic_asset_asset_swap_transaction', return_value={'raw_tx': 'raw-asset-asset-swap'})
    @patch('DeFi.views._derive_user_wif_for_address', side_effect=['seller-wif', 'buyer-wif'])
    @patch('DeFi.views._get_user_primary_address', side_effect=['seller-address', 'buyer-address'])
    def test_acceptance_supports_fungible_settlement_assets(
        self,
        _mock_primary_address,
        _mock_derive_wif,
        mock_create_asset_asset_swap,
        _mock_available,
        _mock_sign,
        _mock_broadcast,
    ):
        TrackedAsset.objects.create(
            symbol='TOKEN/SUB',
            network_mode='testnet',
            asset_type=TrackedAsset.ASSET_TYPE_SUB,
            units=2,
        )
        self.swap_offer.request_token = 'TOKEN/SUB'
        self.swap_offer.request_amount = Decimal('5.123')
        self.swap_offer.save(update_fields=['request_token', 'request_amount', 'updated_at'])

        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)
        response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('my_swap_history'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'completed')
        mock_create_asset_asset_swap.assert_called_once_with(
            seller_address='seller-address',
            buyer_address='buyer-address',
            seller_asset_name='COLLECTIBLE#1',
            seller_asset_quantity=Decimal('1'),
            buyer_asset_name='TOKEN/SUB',
            buyer_asset_quantity=Decimal('5.12'),
        )
        self.assertTrue(
            SwapFundingLock.objects.filter(
                swap_offer=self.swap_offer,
                token_symbol='TOKEN/SUB',
                amount=Decimal('5.12'),
                status='consumed',
            ).exists()
        )

    @patch('DeFi.views._get_available_token_amount')
    def test_non_unique_offer_is_rejected_before_balance_checks(self, mock_available):
        TrackedAsset.objects.create(
            symbol='TOKEN/SUB',
            network_mode='testnet',
            asset_type=TrackedAsset.ASSET_TYPE_SUB,
            units=2,
        )
        self.swap_offer.offer_token = 'TOKEN/SUB'
        self.swap_offer.save(update_fields=['offer_token', 'updated_at'])

        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)
        response = self.client.post(reverse('accept_swap_offer', args=[self.swap_offer.id]))

        self.assertRedirects(response, reverse('available_swap_offers'))
        self.swap_offer.refresh_from_db()
        self.assertEqual(self.swap_offer.status, 'pending')
        self.assertFalse(SwapFundingLock.objects.filter(swap_offer=self.swap_offer).exists())
        mock_available.assert_not_called()


class AtomicSwapChannelReconciliationTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='reconcile-seller', password='testpass123')
        self.policy = MessageChannelPolicy.objects.create(
            channel_key='tome0808_swapflow',
            channel_name='TOME0808~SWAPFLOWV5',
            network_mode='testnet',
            version=5,
            status='active',
            owner_account=self.seller,
            manager_account=self.seller,
            allowed_stages=list(DEFAULT_ALLOWED_STAGES),
            chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
        )
        self.offer = SwapOffer.objects.create(
            initiator=self.seller,
            offer_token='COLLECTIBLE#1',
            offer_amount=Decimal('1'),
            request_token='EVR',
            request_amount=Decimal('2'),
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.subscription = ChannelSubscription.objects.create(
            user=self.seller,
            policy=self.policy,
            role=ChannelSubscription.ROLE_PARTICIPANT,
        )
        self.consumer = ChannelConsumer.objects.create(
            network_mode='testnet',
            consumer_key='reconciliation-test-node',
            display_name='Reconciliation test node',
        )

    def _event(self, *, request_amount='2', aggregate_sequence=1, block_transaction_index=0):
        payload = add_payload_checksum({
            'event_type': 'atomic_swap_transfer',
            'event_version': 1,
            'event_id': str(uuid.uuid4()),
            'created_at': timezone.now().isoformat(),
            'network_mode': 'testnet',
            'aggregate_type': 'atomic_swap',
            'aggregate_id': str(self.offer.reconciliation_id),
            'aggregate_sequence': aggregate_sequence,
            'stage': 'offer_created',
            'correlation_id': str(self.offer.reconciliation_id),
            'transaction_id': '',
            'details': {
                'offer': {'token': 'COLLECTIBLE#1', 'amount': '1'},
                'request': {'token': 'EVR', 'amount': request_amount},
            },
        })
        return ChannelEvent.objects.create(
            policy=self.policy,
            event_id=payload['event_id'],
            event_type=payload['event_type'],
            event_version=payload['event_version'],
            aggregate_type=payload['aggregate_type'],
            aggregate_id=payload['aggregate_id'],
            aggregate_sequence=payload['aggregate_sequence'],
            stage=payload['stage'],
            network_mode=payload['network_mode'],
            payload=payload,
            payload_checksum=payload['payload_checksum'],
            payload_ipfs_cid='QmReconcileEvent',
            channel_txid=uuid.uuid4().hex + uuid.uuid4().hex,
            channel_output_index=0,
            block_height=123,
            block_transaction_index=block_transaction_index,
            block_hash='a' * 64,
            confirmed_at=timezone.now(),
            raw_observation={'channel': self.policy.channel_name},
        )

    def test_reconciliation_is_idempotent_for_a_matching_offer_projection(self):
        event = self._event()

        first_report = reconcile_atomic_swap_subscription(self.subscription, self.consumer)
        second_report = reconcile_atomic_swap_subscription(self.subscription, self.consumer)

        self.assertEqual(first_report['already_applied'], 1)
        self.assertEqual(second_report['processed'], 0)
        self.assertEqual(ChannelEventApplication.objects.filter(event=event).count(), 1)

    def test_reconciliation_orders_events_by_transaction_then_output_index(self):
        self._event(aggregate_sequence=1, block_transaction_index=0)
        self._event(aggregate_sequence=2, block_transaction_index=1)

        report = reconcile_atomic_swap_subscription(self.subscription, self.consumer)

        cursor = self.subscription.cursors.get(consumer=self.consumer)
        self.assertEqual(report['already_applied'], 2)
        self.assertEqual(cursor.last_seen_height, 123)
        self.assertEqual(cursor.last_seen_transaction_index, 1)
        self.assertEqual(cursor.last_seen_output_index, 0)

    def test_reconciliation_blocks_divergent_swap_terms(self):
        self._event(request_amount='3')

        report = reconcile_atomic_swap_subscription(self.subscription, self.consumer)

        self.assertEqual(report['blocked'], 1)
        self.assertTrue(ChannelReconciliationIssue.objects.filter(code='atomic_swap_terms_mismatch').exists())

    def test_reconciliation_blocks_a_missing_aggregate_predecessor(self):
        self._event(aggregate_sequence=2)

        report = reconcile_atomic_swap_subscription(self.subscription, self.consumer)

        self.assertEqual(report['blocked'], 1)
        self.assertTrue(ChannelReconciliationIssue.objects.filter(code='atomic_swap_sequence_gap').exists())
