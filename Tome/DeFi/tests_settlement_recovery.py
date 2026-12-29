"""Failure injection for atomic-swap settlement and its recovery command."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from API.channel_console_lib import DEFAULT_ALLOWED_STAGES
from API.models import AtomicSwapTransferMessage, MessageChannelPolicy
from DeFi.models import P2PSwapTransaction, SwapFundingLock, SwapOffer
from User.testing import confirm_password_recently
from Tome.rpc_client import RPC
from Wallet import rpc


SIGNED_TX = '0200000001' + '22' * 60
SIGNED_TXID = rpc.signed_transaction_id(SIGNED_TX)
NOT_FOUND = "{'code': -5, 'message': 'No such mempool or blockchain transaction. Use gettransaction for wallet transactions.'}"
NO_TXINDEX = "{'code': -5, 'message': 'No such mempool transaction. Use -txindex to enable blockchain transaction queries.'}"
ACCEPTED = [{'txid': SIGNED_TXID, 'allowed': True}]
MISSING_INPUTS = [{'txid': SIGNED_TXID, 'allowed': False, 'reject-reason': 'missing-inputs'}]
SYNCED = {'initialblockdownload': False, 'blocks': 10, 'headers': 10}


class FakeNode:
    """Answers node calls from a table; an exception value is raised."""

    def __init__(self, **answers):
        self.answers = {
            'getrawtransaction': Exception(NOT_FOUND),
            'testmempoolaccept': ACCEPTED,
            'sendrawtransaction': SIGNED_TXID,
            'getblockchaininfo': SYNCED,
            **answers,
        }
        self.calls = []

    def __call__(self, method_name, *args, **_kwargs):
        self.calls.append(method_name)
        answer = self.answers[method_name]
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        return answer

    def use(self):
        return patch.object(type(RPC), '_call_node', side_effect=self)


class BroadcastOutcomeTests(TestCase):
    def test_signed_txid_matches_a_known_transaction(self):
        # The Bitcoin genesis coinbase shares Evrmore's legacy serialization.
        coinbase = (
            '01000000010000000000000000000000000000000000000000000000000000000000000000ffffffff4d'
            '04ffff001d0104455468652054696d65732030332f4a616e2f32303039204368616e63656c6c6f72206f'
            '6e206272696e6b206f66207365636f6e64206261696c6f757420666f722062616e6b73ffffffff0100f2'
            '052a01000000434104678afdb0fe5548271967f1a67130b7105cd6a828e03909a67962e0ea1f61deb649'
            'f6bc3f4cef38c4f35504e51ec112de5c384df7ba0b8d578a4c702b6bf11d5fac00000000'
        )
        self.assertEqual(
            rpc.signed_transaction_id(coinbase),
            '4a5e1e4baab89f3a32518a88c31bc87f618f76673e2cc77ab2127b7afdeda33b',
        )

    def test_send_timeout_is_success_when_the_node_has_the_transaction(self):
        node = FakeNode(
            sendrawtransaction=TimeoutError('timed out'),
            getrawtransaction={'txid': SIGNED_TXID},
        )
        with node.use():
            self.assertEqual(rpc.submit_signed_transaction(SIGNED_TX), SIGNED_TXID)

    def test_send_timeout_is_uncertain_when_the_node_lacks_the_transaction(self):
        with FakeNode(sendrawtransaction=TimeoutError('timed out')).use():
            with self.assertRaises(rpc.BroadcastUncertain) as caught:
                rpc.submit_signed_transaction(SIGNED_TX)
        self.assertEqual(caught.exception.txid, SIGNED_TXID)

    def test_send_refusal_is_definite_only_when_absence_is_proven(self):
        refusal = Exception("{'code': -26, 'message': '16: bad-txns'}")
        with FakeNode(sendrawtransaction=refusal).use():
            with self.assertRaises(rpc.TransactionRejected):
                rpc.submit_signed_transaction(SIGNED_TX)
        with FakeNode(sendrawtransaction=refusal, getrawtransaction=Exception(NO_TXINDEX)).use():
            with self.assertRaises(rpc.BroadcastUncertain):
                rpc.submit_signed_transaction(SIGNED_TX)

    def test_already_known_transaction_is_success(self):
        known = [{'allowed': False, 'reject-reason': '18: txn-already-in-mempool'}]
        node = FakeNode(testmempoolaccept=known)
        with node.use():
            self.assertEqual(rpc.submit_signed_transaction(SIGNED_TX), SIGNED_TXID)
        self.assertNotIn('sendrawtransaction', node.calls)

        in_chain = Exception("{'code': -27, 'message': 'transaction already in block chain'}")
        with FakeNode(sendrawtransaction=in_chain).use():
            self.assertEqual(rpc.submit_signed_transaction(SIGNED_TX), SIGNED_TXID)


class SettlementTestCase(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='seller', password='testpass123')
        self.buyer = User.objects.create_user(username='buyer', password='testpass123')
        self.offer = SwapOffer.objects.create(
            initiator=self.seller,
            offer_token='COLLECTIBLE#1',
            offer_amount=Decimal('1'),
            request_token='EVR',
            request_amount=Decimal('2'),
            expires_at=timezone.now() + timedelta(days=7),
        )

    def assertLocks(self, status, count=2):
        locks = SwapFundingLock.objects.filter(swap_offer=self.offer)
        self.assertEqual({lock.status for lock in locks}, {status})
        self.assertEqual(locks.count(), count)


class SettlementFailureTests(SettlementTestCase):
    """Drive the real accept view against a node that misbehaves."""

    def setUp(self):
        super().setUp()
        MessageChannelPolicy.objects.create(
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
        for target, kwargs in {
            '_get_available_token_amount': {'return_value': Decimal('100')},
            '_get_user_primary_address': {'return_value': 'address'},
            '_derive_user_wif_for_address': {'return_value': 'wif'},
            'create_raw_atomic_asset_evr_swap_transaction': {'return_value': {'raw_tx': 'raw'}},
            'sign_raw_transaction': {'return_value': SIGNED_TX},
            'record_atomic_swap_stage_event': {},
            '_require_swap_fees': {},
        }.items():
            patcher = patch(f'DeFi.views.{target}', **kwargs)
            setattr(self, f'mock_{target.strip("_")}', patcher.start())
            self.addCleanup(patcher.stop)
        self.mock_record_atomic_swap_stage_event.return_value.status = 'broadcasted'
        self.client.force_login(self.buyer)
        confirm_password_recently(self.client)

    def accept(self, node):
        with node.use():
            response = self.client.post(reverse('accept_swap_offer', args=[self.offer.id]))
        self.offer.refresh_from_db()
        return response

    def test_rejection_returns_a_public_offer_to_everyone(self):
        node = FakeNode(testmempoolaccept=MISSING_INPUTS)
        self.accept(node)

        self.assertEqual(self.offer.status, 'pending')
        self.assertIsNone(self.offer.counterparty)
        self.assertEqual(self.offer.settlement_signed_tx, '')
        self.assertIn('missing-inputs', self.offer.settlement_error)
        self.assertLocks('released')
        self.assertNotIn('sendrawtransaction', node.calls)

    def test_rejection_keeps_a_private_offer_private(self):
        self.offer.counterparty = self.buyer
        self.offer.save()
        self.accept(FakeNode(testmempoolaccept=MISSING_INPUTS))

        self.assertEqual(self.offer.status, 'pending')
        self.assertEqual(self.offer.counterparty, self.buyer)

    def test_node_down_before_sending_leaves_the_offer_retryable(self):
        self.accept(FakeNode(testmempoolaccept=ConnectionError('refused')))
        self.assertEqual(self.offer.status, 'pending')

        self.accept(FakeNode())
        self.assertEqual(self.offer.status, 'completed')
        self.assertEqual(P2PSwapTransaction.objects.count(), 1)

    def test_timeout_after_sending_keeps_the_signed_transaction(self):
        self.accept(FakeNode(sendrawtransaction=TimeoutError('timed out')))

        self.assertEqual(self.offer.status, 'settling')
        self.assertEqual(self.offer.settlement_temp_txid, SIGNED_TXID)
        self.assertEqual(self.offer.settlement_signed_tx, SIGNED_TX)
        self.assertLocks('locked')

    def test_seller_cannot_cancel_after_signing(self):
        self.accept(FakeNode(sendrawtransaction=TimeoutError('timed out')))
        self.client.force_login(self.seller)
        confirm_password_recently(self.client)
        self.client.post(reverse('cancel_swap_offer', args=[self.offer.id]))

        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, 'settling')
        self.assertLocks('locked')

    def test_cancel_during_signing_stops_the_broadcast(self):
        def cancel_then_sign(*_args, **_kwargs):
            SwapOffer.objects.filter(pk=self.offer.pk).update(status='cancelled')
            return SIGNED_TX

        self.mock_sign_raw_transaction.side_effect = cancel_then_sign
        node = FakeNode()
        self.accept(node)

        self.assertEqual(self.offer.status, 'cancelled')
        self.assertNotIn('testmempoolaccept', node.calls)
        self.assertNotIn('sendrawtransaction', node.calls)

    def test_crash_after_broadcast_is_completed_by_recovery(self):
        with patch('DeFi.views.complete_swap_settlement', side_effect=SystemError('killed')):
            with self.assertRaises(SystemError):
                self.accept(FakeNode())
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, 'settling')

        with FakeNode(getrawtransaction={'txid': SIGNED_TXID}).use():
            call_command('reconcile_swap_settlements', '--min-age-minutes=0', stdout=StringIO())
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, 'completed')
        self.assertEqual(self.offer.settlement_txid, SIGNED_TXID)
        self.assertLocks('consumed')

    def test_event_failure_does_not_undo_a_settled_swap(self):
        def fail_final_event(*_args, stage, **_kwargs):
            if stage == 'settlement_broadcasted':
                raise RuntimeError('channel down')
            return self.mock_record_atomic_swap_stage_event.return_value

        self.mock_record_atomic_swap_stage_event.side_effect = fail_final_event
        self.accept(FakeNode())
        self.assertEqual(self.offer.status, 'completed')


class SettlementRecoveryTests(SettlementTestCase):
    def setUp(self):
        super().setUp()
        self.settle()

    def settle(self, *, signed_tx=SIGNED_TX, txid=SIGNED_TXID, age=timedelta(hours=1), public=True):
        started = timezone.now() - age
        SwapOffer.objects.filter(pk=self.offer.pk).update(
            status='settling',
            counterparty=self.buyer,
            settlement_temp_txid=txid,
            settlement_signed_tx=signed_tx,
            settlement_offer_was_public=public,
            settlement_started_at=started,
            updated_at=started,
        )
        SwapFundingLock.objects.all().delete()
        for user, token in ((self.seller, 'COLLECTIBLE#1'), (self.buyer, 'EVR')):
            SwapFundingLock.objects.create(
                swap_offer=self.offer, user=user, token_symbol=token, amount=Decimal('1'),
            )

    def recover(self, node, *args):
        output = StringIO()
        with node.use():
            call_command('reconcile_swap_settlements', *args, stdout=output)
        self.offer.refresh_from_db()
        return output.getvalue()

    def test_found_transaction_completes_once(self):
        node = FakeNode(getrawtransaction={'txid': SIGNED_TXID})
        self.assertIn('completed=1', self.recover(node))
        self.assertIn('nothing to do', self.recover(node))

        self.assertEqual(self.offer.status, 'completed')
        self.assertEqual(P2PSwapTransaction.objects.get().tx_hash, SIGNED_TXID)
        self.assertEqual(AtomicSwapTransferMessage.objects.count(), 1)
        self.assertLocks('consumed')

    def test_crash_before_signing_is_released(self):
        self.settle(signed_tx='', txid='')
        self.assertIn('released=1', self.recover(FakeNode()))
        self.assertEqual(self.offer.status, 'pending')
        self.assertIsNone(self.offer.counterparty)
        self.assertLocks('released')

    def test_private_offer_stays_private_when_released(self):
        self.settle(signed_tx='', txid='', public=False)
        self.recover(FakeNode())
        self.assertEqual(self.offer.counterparty, self.buyer)

    def test_recent_settlement_is_left_alone(self):
        self.settle(age=timedelta(minutes=1))
        node = FakeNode(getrawtransaction={'txid': SIGNED_TXID})
        self.assertIn('nothing to do', self.recover(node))
        self.assertEqual(node.calls, [])

    def test_unanswered_questions_change_nothing(self):
        for node in (
            FakeNode(getrawtransaction=ConnectionError('refused')),
            FakeNode(getrawtransaction=Exception(NO_TXINDEX)),
            FakeNode(testmempoolaccept=ConnectionError('refused')),
            FakeNode(
                testmempoolaccept=MISSING_INPUTS,
                getblockchaininfo={'initialblockdownload': True, 'blocks': 1, 'headers': 10},
            ),
        ):
            with self.subTest(node.answers):
                self.assertIn('unknown=1', self.recover(node, '--rebroadcast'))
                self.assertEqual(self.offer.status, 'settling')
                self.assertLocks('locked')

    def test_spent_inputs_release_the_offer(self):
        self.assertIn('released=1', self.recover(FakeNode(testmempoolaccept=MISSING_INPUTS)))
        self.assertEqual(self.offer.status, 'pending')
        self.assertEqual(self.offer.settlement_signed_tx, '')

    def test_other_rejections_need_an_operator(self):
        conflict = [{'allowed': False, 'reject-reason': '18: txn-mempool-conflict'}]
        self.assertIn('needs_operator=1', self.recover(FakeNode(testmempoolaccept=conflict)))
        self.assertEqual(self.offer.status, 'settling')

    def test_nothing_is_sent_without_the_flag(self):
        node = FakeNode()
        self.assertIn('needs_rebroadcast=1', self.recover(node))
        self.assertNotIn('sendrawtransaction', node.calls)

    def test_rebroadcast_completes_the_swap(self):
        node = FakeNode()
        self.assertIn('completed=1', self.recover(node, '--rebroadcast'))
        self.assertEqual(node.calls.count('sendrawtransaction'), 1)
        self.assertEqual(self.offer.settlement_txid, SIGNED_TXID)

    def test_old_settlement_is_never_resent(self):
        self.settle(age=timedelta(days=3))
        node = FakeNode()
        self.assertIn('needs_operator=1', self.recover(node, '--rebroadcast'))
        self.assertNotIn('sendrawtransaction', node.calls)

    def test_offer_without_a_signed_transaction_needs_an_operator(self):
        self.settle(signed_tx='', txid='temp-legacy')
        self.assertIn('needs_operator=1', self.recover(FakeNode()))
        self.assertEqual(self.offer.status, 'settling')

        self.recover(FakeNode(), f'--release-offer={self.offer.pk}')
        self.assertEqual(self.offer.status, 'pending')

    def test_operator_release_refuses_a_settled_or_unverifiable_swap(self):
        for node in (
            FakeNode(getrawtransaction={'txid': SIGNED_TXID}),
            FakeNode(getrawtransaction=ConnectionError('refused')),
        ):
            with self.subTest(node.answers), self.assertRaises(CommandError):
                self.recover(node, f'--release-offer={self.offer.pk}')
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, 'settling')

    def test_operator_release_refuses_an_offer_that_is_not_settling(self):
        self.recover(FakeNode(getrawtransaction={'txid': SIGNED_TXID}))
        with self.assertRaises(CommandError):
            self.recover(FakeNode(), f'--release-offer={self.offer.pk}')
        self.assertEqual(self.offer.status, 'completed')
