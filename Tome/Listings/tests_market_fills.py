from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from User.testing import confirm_password_recently
from Wallet.rpc import BroadcastUncertain, InsufficientSpendableBalance, TransactionRejected

from .fills import begin_fill, mark_fill_uncertain
from .models import (
    BalanceLock,
    LimitOrder,
    MarketFillSettlement,
    MarketOrder,
    OrderExecution,
    StopLossOrder,
    TradingPair,
)
from .views import _match_order, _sync_order_balance_lock


SETTLE = 'Listings.views._settle_market_fill'
BALANCE = 'Listings.views._get_verified_available_token_balance'
LOOKUP = 'Listings.management.commands.reconcile_market_fills.RPC.getrawtransaction'


def txid(character):
    return character * 64


def uncertain(value):
    error = BroadcastUncertain('connection dropped')
    error.txid = value
    return error


class MarketFillTestCase(TransactionTestCase):
    """TransactionTestCase, so commits behave as they do in production."""

    def setUp(self):
        self.seller = User.objects.create_user(username='seller', password='testpass123')
        self.other_seller = User.objects.create_user(username='other', password='testpass123')
        self.buyer = User.objects.create_user(username='buyer', password='testpass123')
        self.pair = TradingPair.objects.create(base_token='TOKEN', quote_token='EVR', network_mode='testnet')
        balance = patch(BALANCE, return_value=Decimal('1000'))
        self.mock_balance = balance.start()
        self.addCleanup(balance.stop)
        units = patch('Listings.views.get_asset_units', return_value=8)
        units.start()
        self.addCleanup(units.stop)
        asset_units = patch('Wallet.asset_units.rpc_client.get_asset_data', return_value={'units': 8})
        asset_units.start()
        self.addCleanup(asset_units.stop)

    def order(self, user, side, price, quantity):
        order = LimitOrder.objects.create(
            user=user, trading_pair=self.pair, side=side,
            price=Decimal(price), quantity=Decimal(quantity),
        )
        _sync_order_balance_lock(order)
        return order

    def stop(self, user, side, trigger_price, quantity, **extra):
        return StopLossOrder.objects.create(
            user=user, trading_pair=self.pair, side=side,
            trigger_price=Decimal(trigger_price), quantity=Decimal(quantity), **extra,
        )

    def post_market_order(self, side='buy', quantity='2'):
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)
        return self.client.post(
            reverse('place_market_order'),
            {'pair_id': self.pair.pk, 'side': side, 'quantity': quantity},
            follow=True,
        )


class FillIsolationTests(MarketFillTestCase):
    def test_failed_fill_keeps_the_earlier_fill_of_a_limit_order(self):
        first = self.order(self.seller, 'sell', '1', '1')
        second = self.order(self.other_seller, 'sell', '2', '1')
        taker = self.order(self.buyer, 'buy', '2', '2')

        with patch(SETTLE, side_effect=[txid('a'), TransactionRejected('mempool rejected')]):
            problem = _match_order(taker)

        for order in (first, second, taker):
            order.refresh_from_db()
        self.assertIn('mempool rejected', problem)
        self.assertEqual(OrderExecution.objects.get().tx_hash, txid('a'))
        self.assertEqual((first.status, second.status, taker.status), ('filled', 'pending', 'partial'))
        self.assertEqual(taker.filled_quantity, Decimal('1'))
        self.assertEqual((second.held_quantity, taker.held_quantity), (Decimal('0'), Decimal('0')))
        self.assertEqual(BalanceLock.objects.get(limit_order=taker).amount, Decimal('2'))

    def test_failed_fill_keeps_the_earlier_fill_of_a_market_order(self):
        self.order(self.seller, 'sell', '1', '1')
        self.order(self.other_seller, 'sell', '2', '1')

        with patch(SETTLE, side_effect=[txid('a'), TransactionRejected('mempool rejected')]):
            response = self.post_market_order()

        self.assertContains(response, 'Market order partially executed')
        self.assertContains(response, 'mempool rejected')
        self.assertEqual(OrderExecution.objects.count(), 1)
        market_order = MarketOrder.objects.get()
        self.assertEqual((market_order.quantity, market_order.tx_hash), (Decimal('1'), txid('a')))
        self.assertFalse(BalanceLock.objects.filter(user=self.buyer, status='locked').exists())
        self.assertEqual(BalanceLock.objects.get(market_order=market_order).status, 'consumed')

    def test_fill_is_committed_before_its_broadcast(self):
        self.order(self.seller, 'sell', '1', '1')
        taker = self.order(self.buyer, 'buy', '1', '1')

        def settle(*_args, **_kwargs):
            self.assertFalse(connection.in_atomic_block)
            self.assertEqual(MarketFillSettlement.objects.get().status, 'broadcasting')
            self.assertEqual(LimitOrder.objects.get(pk=taker.pk).matchable_quantity, 0)
            return txid('a')

        with patch(SETTLE, side_effect=settle):
            self.assertEqual(_match_order(taker), '')
        self.assertEqual(MarketFillSettlement.objects.get().status, 'settled')

    def test_limit_order_stays_placed_when_its_fill_fails(self):
        self.order(self.seller, 'sell', '1', '1')
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)

        with patch(SETTLE, side_effect=TransactionRejected('mempool rejected')):
            response = self.client.post(
                reverse('place_limit_order'),
                {'pair_id': self.pair.pk, 'side': 'buy', 'price': '1', 'quantity': '1'},
                follow=True,
            )

        self.assertContains(response, 'order placed successfully')
        self.assertContains(response, 'mempool rejected')
        self.assertEqual(LimitOrder.objects.get(user=self.buyer).status, 'pending')


class UncertainFillTests(MarketFillTestCase):
    def uncertain_limit_fill(self, value=txid('b')):
        maker = self.order(self.seller, 'sell', '1', '1')
        taker = self.order(self.buyer, 'buy', '1', '1')
        with patch(SETTLE, side_effect=uncertain(value)):
            problem = _match_order(taker)
        self.assertIn('not confirmed yet', problem)
        return maker, taker, MarketFillSettlement.objects.get()

    def reconcile(self, **options):
        output = StringIO()
        call_command('reconcile_market_fills', stdout=output, **options)
        return output.getvalue()

    def test_uncertain_quantity_is_not_matched_again(self):
        maker, taker, settlement = self.uncertain_limit_fill()

        with patch(SETTLE) as mock_settle:
            _match_order(taker)
            response = self.post_market_order(quantity='1')

        mock_settle.assert_not_called()
        self.assertContains(response, 'No orders available for immediate execution.')
        self.assertEqual((settlement.status, settlement.txid), ('uncertain', txid('b')))
        self.assertEqual(BalanceLock.objects.get(limit_order=maker).status, 'locked')
        self.assertFalse(OrderExecution.objects.exists())

    def test_cancelling_an_order_keeps_its_uncertain_quantity_reserved(self):
        _maker, taker, settlement = self.uncertain_limit_fill()
        self.client.login(username='buyer', password='testpass123')
        confirm_password_recently(self.client)

        self.client.post(reverse('cancel_order', args=[taker.pk]))

        lock = BalanceLock.objects.get(limit_order=taker)
        self.assertEqual((lock.status, lock.amount), ('locked', Decimal('1')))
        with patch(LOOKUP, side_effect=Exception('No such mempool or blockchain transaction')):
            self.reconcile(release=settlement.pk)
        lock.refresh_from_db()
        taker.refresh_from_db()
        self.assertEqual((lock.status, taker.status), ('released', 'cancelled'))

    def test_reconcile_settles_a_transaction_found_on_the_network(self):
        maker, taker, settlement = self.uncertain_limit_fill()

        with patch(LOOKUP, return_value={'txid': txid('b')}):
            self.assertIn('Settled 1 fill(s); 0 need', self.reconcile())
            self.assertIn('Settled 0 fill(s); 0 need', self.reconcile())

        for item in (maker, taker, settlement):
            item.refresh_from_db()
        self.assertEqual((maker.status, taker.status, settlement.status), ('filled', 'filled', 'settled'))
        self.assertEqual(taker.held_quantity, Decimal('0'))
        self.assertEqual(OrderExecution.objects.get().tx_hash, txid('b'))

    def test_reconcile_never_releases_by_itself(self):
        _maker, taker, _settlement = self.uncertain_limit_fill()

        with patch(LOOKUP, side_effect=Exception('No such mempool or blockchain transaction')):
            self.assertIn('needs an operator', self.reconcile())

        taker.refresh_from_db()
        self.assertEqual(taker.matchable_quantity, 0)

    def test_release_needs_proof_that_the_transaction_is_unknown(self):
        _maker, taker, settlement = self.uncertain_limit_fill()

        with patch(LOOKUP, return_value={'txid': txid('b')}):
            with self.assertRaisesMessage(CommandError, 'is on the network'):
                self.reconcile(release=settlement.pk)
        no_index = 'No such mempool transaction. Use -txindex to enable blockchain transaction queries'
        for error in ('connection refused', no_index):
            with patch(LOOKUP, side_effect=Exception(error)):
                with self.assertRaisesMessage(CommandError, 'Could not check'):
                    self.reconcile(release=settlement.pk)
        with patch(LOOKUP, side_effect=Exception('No such mempool or blockchain transaction')):
            self.reconcile(release=settlement.pk)

        taker.refresh_from_db()
        self.assertEqual((taker.matchable_quantity, taker.status), (Decimal('1'), 'pending'))

    def test_interrupted_broadcast_is_held_until_an_operator_supplies_the_txid(self):
        maker = self.order(self.seller, 'sell', '1', '1')
        taker = self.order(self.buyer, 'buy', '1', '1')
        with patch(SETTLE, side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                _match_order(taker)
        settlement = MarketFillSettlement.objects.get()

        self.assertEqual(settlement.status, 'broadcasting')
        self.assertIn('0 need', self.reconcile())
        MarketFillSettlement.objects.update(created_at=timezone.now() - timedelta(hours=1))
        self.assertIn('no transaction id was recorded', self.reconcile())
        with patch(LOOKUP, return_value={'txid': txid('c')}):
            self.reconcile(settle=settlement.pk, txid=txid('c'))

        maker.refresh_from_db()
        self.assertEqual(maker.status, 'filled')

    def test_uncertain_market_order_reserves_taker_funds_and_settles_later(self):
        self.order(self.seller, 'sell', '3', '1')
        with patch(SETTLE, side_effect=uncertain(txid('d'))):
            response = self.post_market_order(quantity='1')

        self.assertContains(response, 'not confirmed yet')
        self.assertFalse(MarketOrder.objects.exists())
        lock = BalanceLock.objects.get(user=self.buyer)
        self.assertEqual((lock.status, lock.asset_symbol, lock.amount), ('locked', 'EVR', Decimal('3')))

        with patch(LOOKUP, return_value={'txid': txid('d')}):
            self.reconcile()

        lock.refresh_from_db()
        market_order = MarketOrder.objects.get()
        self.assertEqual((market_order.quantity, market_order.tx_hash), (Decimal('1'), txid('d')))
        self.assertEqual((lock.status, lock.market_order), ('consumed', market_order))

    @patch('Listings.views.create_and_send_atomic_asset_evr_swap_transaction', return_value={'txid': ''})
    @patch('Listings.views._derive_user_wif_for_address', return_value='wif')
    @patch('Listings.views._get_user_primary_address', return_value='address')
    def test_broadcast_without_a_usable_txid_is_uncertain(self, _address, _wif, _send):
        self.order(self.seller, 'sell', '1', '1')
        taker = self.order(self.buyer, 'buy', '1', '1')

        _match_order(taker)

        self.assertEqual(MarketFillSettlement.objects.get().status, 'uncertain')


class RemotePersonTests(MarketFillTestCase):
    """Fills whose other side is on another copy of the site, and is None here."""

    def fill(self, side):
        order = self.order(self.seller, side, '3', '5')
        here = {'seller': self.seller, 'seller_order': order} if side == 'sell' else {
            'buyer': self.seller, 'buyer_order': order,
        }
        settlement = begin_fill(**{
            'trading_pair': self.pair, 'buyer': None, 'seller': None, 'price': order.price, 'quantity': Decimal('2'),
            'txid': txid('a'), **here,
        })
        return order, settlement

    def test_reconcile_settles_both_sides(self):
        for side in ('sell', 'buy'):
            with self.subTest(side):
                MarketFillSettlement.objects.update(txid='')  # another trade has another id
                order, settlement = self.fill(side)
                self.assertEqual((settlement.txid, settlement.taker_lock), (txid('a'), None))
                self.assertEqual(LimitOrder.objects.get(pk=order.pk).matchable_quantity, 3)
                mark_fill_uncertain(settlement, txid('a'), 'dropped')
                with patch(LOOKUP, return_value={'txid': txid('a')}):
                    call_command('reconcile_market_fills', stdout=StringIO())
                order.refresh_from_db()
                self.assertEqual((order.status, order.filled_quantity, order.held_quantity), ('partial', 2, 0))
                trade = OrderExecution.objects.latest('pk')
                self.assertEqual(
                    (trade.seller, trade.buyer), (self.seller, None) if side == 'sell' else (None, self.seller),
                )
                self.assertEqual(BalanceLock.objects.get(limit_order=order).amount, 3 if side == 'sell' else 9)
        # Nothing is written down for the person elsewhere.
        self.assertFalse(MarketOrder.objects.exists())
        self.assertEqual(BalanceLock.objects.count(), 2)

    def test_release_and_an_amount_that_is_gone(self):
        order, settlement = self.fill('sell')
        self.assertIsNone(begin_fill(
            trading_pair=self.pair, buyer=None, seller=self.seller, seller_order=order, price=order.price,
            quantity=Decimal('3.1'), txid=txid('b'),
        ))
        with patch(LOOKUP, side_effect=Exception('No such mempool or blockchain transaction')):
            call_command('reconcile_market_fills', release=settlement.pk, stdout=StringIO())
        order.refresh_from_db()
        self.assertEqual((order.matchable_quantity, BalanceLock.objects.get().amount), (5, 5))


class StopLossExecutionTests(MarketFillTestCase):
    def trade_at(self, price):
        """Record a trade, then match an order too far from the market to fill, running stops."""
        OrderExecution.objects.create(
            trading_pair=self.pair, buyer=self.other_seller, seller=self.seller,
            price=Decimal(price), quantity=Decimal('1'), tx_hash=txid('0'),
        )
        _match_order(self.order(self.other_seller, 'sell', '10000', '1'))

    def test_reached_stop_sells_into_the_book(self):
        bid = self.order(self.buyer, 'buy', '4', '2')
        stop = self.stop(self.seller, 'sell', '5', '2')
        untouched = self.stop(self.seller, 'sell', '3', '1')

        with patch(SETTLE, return_value=txid('e')):
            self.trade_at('5')

        for order in (bid, stop, untouched):
            order.refresh_from_db()
        self.assertEqual((stop.status, stop.executed_price, stop.tx_hash), ('executed', Decimal('4'), txid('e')))
        self.assertIsNotNone(stop.triggered_at)
        self.assertEqual((bid.status, untouched.status), ('filled', 'pending'))
        self.assertEqual(MarketOrder.objects.get().user, self.seller)

    def test_reached_buy_stop_buys_from_the_book(self):
        self.order(self.seller, 'sell', '6', '1')
        stop = self.stop(self.buyer, 'buy', '5', '1')

        with patch(SETTLE, return_value=txid('e')):
            self.trade_at('5')

        stop.refresh_from_db()
        self.assertEqual((stop.status, stop.executed_price), ('executed', Decimal('6')))

    def test_market_order_triggers_stops(self):
        self.order(self.seller, 'sell', '6', '1')
        self.order(self.other_seller, 'sell', '7', '1')
        third = User.objects.create_user(username='third', password='testpass123')
        stop = self.stop(third, 'buy', '6', '1')

        with patch(SETTLE, side_effect=[txid('1'), txid('2')]):
            self.post_market_order(quantity='1')

        stop.refresh_from_db()
        self.assertEqual((stop.status, stop.executed_price), ('executed', Decimal('7')))

    def test_cascading_stops_each_run_once(self):
        self.order(self.buyer, 'buy', '4', '1')
        self.order(self.buyer, 'buy', '3', '1')
        first = self.stop(self.seller, 'sell', '5', '1')
        second = self.stop(self.other_seller, 'sell', '4', '1')

        with patch(SETTLE, side_effect=[txid('1'), txid('2')]) as mock_settle:
            self.trade_at('5')

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.executed_price, second.executed_price), (Decimal('4'), Decimal('3')))
        self.assertEqual((first.status, second.status), ('executed', 'executed'))
        self.assertEqual(mock_settle.call_count, 2)

    def test_partial_liquidity_keeps_the_rest_triggered_until_it_can_fill(self):
        self.order(self.buyer, 'buy', '4', '1')
        stop = self.stop(self.seller, 'sell', '5', '3')
        with patch(SETTLE, return_value=txid('1')):
            self.trade_at('5')
        stop.refresh_from_db()
        self.assertEqual((stop.status, stop.filled_quantity), ('triggered', Decimal('1')))

        with patch(SETTLE, return_value=txid('2')):
            _match_order(self.order(self.buyer, 'buy', '2', '2'))

        stop.refresh_from_db()
        self.assertEqual((stop.status, stop.filled_quantity), ('executed', Decimal('3')))
        self.assertEqual(stop.executed_price, Decimal('2.66666667'))

    def test_empty_book_leaves_the_stop_triggered_and_cancellable(self):
        stop = self.stop(self.other_seller, 'sell', '5', '1')
        with patch(SETTLE) as mock_settle:
            self.trade_at('5')

        stop.refresh_from_db()
        mock_settle.assert_not_called()
        self.assertEqual(stop.status, 'triggered')
        self.assertIn('No orders available', stop.last_error)
        self.client.login(username='other', password='testpass123')
        confirm_password_recently(self.client)
        self.client.post(reverse('cancel_stop_loss', args=[stop.pk]))
        stop.refresh_from_db()
        self.assertEqual(stop.status, 'cancelled')

    def test_unfunded_stop_fails(self):
        self.order(self.buyer, 'buy', '4', '1')
        stop = self.stop(self.seller, 'sell', '5', '1')
        self.mock_balance.return_value = Decimal('0')

        with patch(SETTLE) as mock_settle:
            self.trade_at('5')

        stop.refresh_from_db()
        mock_settle.assert_not_called()
        self.assertEqual(stop.status, 'failed')
        self.assertIn('Insufficient TOKEN balance', stop.last_error)

    def test_deferred_or_rejected_stop_is_retried_later(self):
        self.order(self.buyer, 'buy', '4', '1')
        stop = self.stop(self.seller, 'sell', '5', '1')

        for error in (InsufficientSpendableBalance('awaiting change'), TransactionRejected('rejected')):
            with patch(SETTLE, side_effect=error):
                self.trade_at('5')
            stop.refresh_from_db()
            self.assertEqual(stop.status, 'triggered')
        with patch(SETTLE, return_value=txid('3')):
            self.trade_at('5')

        stop.refresh_from_db()
        self.assertEqual((stop.status, stop.last_error), ('executed', ''))

    def test_uncertain_stop_is_not_sent_twice(self):
        self.order(self.buyer, 'buy', '4', '1')
        self.order(self.buyer, 'buy', '3', '1')
        stop = self.stop(self.seller, 'sell', '5', '1')
        with patch(SETTLE, side_effect=uncertain(txid('f'))):
            self.trade_at('5')

        with patch(SETTLE) as mock_settle:
            self.trade_at('5')
        mock_settle.assert_not_called()

        with patch(LOOKUP, return_value={'txid': txid('f')}):
            call_command('reconcile_market_fills', stdout=StringIO())
        stop.refresh_from_db()
        self.assertEqual((stop.status, stop.tx_hash), ('executed', txid('f')))
