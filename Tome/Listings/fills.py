"""Durable order-book fills: reserve before broadcast, finalize or release after."""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import (
    BalanceLock,
    LimitOrder,
    MarketFillSettlement,
    MarketOrder,
    OrderExecution,
    StopLossOrder,
)


OPEN_ORDER_STATUSES = {'pending', 'partial'}


class UnverifiedSettlement(Exception):
    """A broadcast call returned without a usable transaction id."""

    def __init__(self, message, txid=''):
        super().__init__(message)
        self.txid = txid


def _order_reservation(order):
    # A cancelled order still reserves what an unresolved settlement may spend.
    quantity = order.remaining_quantity if order.status in OPEN_ORDER_STATUSES else order.held_quantity
    if order.side == 'buy':
        return order.trading_pair.quote_token, quantity * order.price
    return order.trading_pair.base_token, quantity


def sync_order_balance_lock(order):
    asset_symbol, amount = _order_reservation(order)
    balance_lock = BalanceLock.objects.filter(limit_order=order).first()
    if amount <= 0:
        if balance_lock and balance_lock.status == 'locked':
            balance_lock.status = 'consumed' if order.status == 'filled' else 'released'
            balance_lock.amount = Decimal('0')
            balance_lock.released_at = timezone.now()
            balance_lock.save(update_fields=['status', 'amount', 'released_at'])
        return balance_lock

    if balance_lock is None:
        return BalanceLock.objects.create(
            user=order.user,
            asset_symbol=asset_symbol,
            amount=amount,
            status='locked',
            limit_order=order,
        )

    balance_lock.asset_symbol = asset_symbol
    balance_lock.amount = amount
    balance_lock.status = 'locked'
    balance_lock.released_at = None
    balance_lock.save(update_fields=['asset_symbol', 'amount', 'status', 'released_at'])
    return balance_lock


def _lock_orders(*order_ids):
    """Lock orders in primary-key order so concurrent fills cannot deadlock."""
    wanted = [order_id for order_id in order_ids if order_id]
    return {
        order.pk: order
        for order in LimitOrder.objects.select_for_update().select_related(
            'trading_pair', 'user',
        ).filter(pk__in=wanted).order_by('pk')
    }


def begin_fill(
    *,
    trading_pair,
    buyer,
    seller,
    price,
    quantity,
    buyer_order=None,
    seller_order=None,
    stop_loss_order=None,
    txid='',
    signed_tx='',
):
    """Hold the matched quantity durably, or return None if it is no longer available.

    Someone on another copy of DeFi Tome is None. Their transaction is known beforehand, as txid.
    """
    with transaction.atomic():
        if txid and MarketFillSettlement.objects.filter(txid=txid).exclude(
            status=MarketFillSettlement.STATUS_RELEASED,
        ).exists():
            return None  # the same transaction, sent here twice
        if stop_loss_order is not None:
            stop_loss_order = StopLossOrder.objects.select_for_update().get(pk=stop_loss_order.pk)
            if stop_loss_order.status != 'triggered' or stop_loss_order.executable_quantity < quantity:
                return None

        orders = _lock_orders(
            buyer_order.pk if buyer_order else None,
            seller_order.pk if seller_order else None,
        )
        for order in orders.values():
            if order.status not in OPEN_ORDER_STATUSES or order.matchable_quantity < quantity:
                return None
        for order in orders.values():
            order.held_quantity += quantity
            order.save(update_fields=['held_quantity', 'updated_at'])

        taker_lock = None
        if (buyer_order is None and buyer) or (seller_order is None and seller):
            taker_buys = buyer_order is None
            taker_lock = BalanceLock.objects.create(
                user=buyer if taker_buys else seller,
                asset_symbol=trading_pair.quote_token if taker_buys else trading_pair.base_token,
                amount=quantity * price if taker_buys else quantity,
                status='locked',
            )
        return MarketFillSettlement.objects.create(
            trading_pair=trading_pair,
            buyer=buyer,
            seller=seller,
            price=price,
            quantity=quantity,
            buyer_order=buyer_order,
            seller_order=seller_order,
            stop_loss_order=stop_loss_order,
            taker_lock=taker_lock,
            txid=txid,
            signed_tx=signed_tx,
        )


def _lock_open_settlement(settlement):
    locked = MarketFillSettlement.objects.select_for_update().get(pk=settlement.pk)
    if locked.status not in MarketFillSettlement.OPEN_STATUSES:
        raise ValueError(f'Settlement {locked.pk} is already {locked.status}.')
    return locked


def _close_taker_lock(settlement, status):
    if settlement.taker_lock_id:
        BalanceLock.objects.filter(pk=settlement.taker_lock_id).update(
            status=status,
            released_at=timezone.now(),
        )


def _record_stop_loss_fill(settlement, txid):
    stop_order = StopLossOrder.objects.select_for_update().get(pk=settlement.stop_loss_order_id)
    previous_cost = stop_order.filled_quantity * (stop_order.executed_price or 0)
    stop_order.filled_quantity += settlement.quantity
    stop_order.executed_price = (
        (previous_cost + settlement.quantity * settlement.price) / stop_order.filled_quantity
    ).quantize(Decimal('0.00000001'))
    stop_order.tx_hash = txid
    if stop_order.filled_quantity >= stop_order.quantity:
        stop_order.status = 'executed'
        stop_order.last_error = ''
    stop_order.save(update_fields=['filled_quantity', 'executed_price', 'tx_hash', 'status', 'last_error'])


def settle_fill(settlement, txid):
    """Record a fill whose transaction is known to the network."""
    with transaction.atomic():
        locked = _lock_open_settlement(settlement)
        locked.execution = OrderExecution.objects.create(
            trading_pair=locked.trading_pair,
            buyer=locked.buyer,
            seller=locked.seller,
            price=locked.price,
            quantity=locked.quantity,
            buyer_order=locked.buyer_order,
            seller_order=locked.seller_order,
            tx_hash=txid,
        )
        for order in _lock_orders(locked.buyer_order_id, locked.seller_order_id).values():
            order.held_quantity -= locked.quantity
            order.filled_quantity += locked.quantity
            if order.filled_quantity >= order.quantity:
                order.status = 'filled'
            elif order.status != 'cancelled':
                order.status = 'partial'
            order.save(update_fields=['held_quantity', 'filled_quantity', 'status', 'updated_at'])
            sync_order_balance_lock(order)
        _close_taker_lock(locked, 'consumed')
        if locked.stop_loss_order_id:
            _record_stop_loss_fill(locked, txid)
        locked.status = MarketFillSettlement.STATUS_SETTLED
        locked.txid = txid
        locked.error = ''
        locked.save(update_fields=['execution', 'status', 'txid', 'error', 'updated_at'])
    settlement.refresh_from_db()
    return settlement


def settle_reconciled_fill(settlement, txid):
    """Settle a fill found after its request ended, adding the taker's order record."""
    with transaction.atomic():
        settled = settle_fill(settlement, txid)
        if (settled.buyer_order_id is None and settled.buyer) or (settled.seller_order_id is None and settled.seller):
            taker_buys = settled.buyer_order_id is None
            market_order = MarketOrder.objects.create(
                user=settled.buyer if taker_buys else settled.seller,
                trading_pair=settled.trading_pair,
                side='buy' if taker_buys else 'sell',
                quantity=settled.quantity,
                executed_price=settled.price,
                status='executed',
                tx_hash=txid,
            )
            BalanceLock.objects.filter(pk=settled.taker_lock_id).update(market_order=market_order)
    return settled


def release_fill(settlement, error=''):
    """Undo the hold of a fill that is known not to have settled."""
    with transaction.atomic():
        locked = _lock_open_settlement(settlement)
        for order in _lock_orders(locked.buyer_order_id, locked.seller_order_id).values():
            order.held_quantity -= locked.quantity
            order.save(update_fields=['held_quantity', 'updated_at'])
            sync_order_balance_lock(order)
        _close_taker_lock(locked, 'released')
        locked.status = MarketFillSettlement.STATUS_RELEASED
        locked.error = error
        locked.save(update_fields=['status', 'error', 'updated_at'])
    settlement.refresh_from_db()
    return settlement


def mark_fill_uncertain(settlement, txid, error=''):
    """Keep the hold and remember the transaction to look for."""
    MarketFillSettlement.objects.filter(
        pk=settlement.pk,
        status=MarketFillSettlement.STATUS_BROADCASTING,
    ).update(
        status=MarketFillSettlement.STATUS_UNCERTAIN,
        txid=txid,
        error=error,
        updated_at=timezone.now(),
    )
    settlement.refresh_from_db()
    return settlement
