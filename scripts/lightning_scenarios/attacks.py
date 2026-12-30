"""Ways to lose an asset or a payment that a review found, tried on real nodes.

Each one is a buyer, a second worker or a change of node arriving at the worst moment.
"""
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import check

from lightning_scenarios.trades import ASSET, amounts, buy, held, listing_for, until, work


def run(world):
    for scenario in (own_item_on_the_lock, paid_while_cancelling, slow_worker, two_sales_at_once, seller_changes_node):
        started = time.monotonic()
        scenario(world)
        print(f'      {scenario.__name__} ({time.monotonic() - started:.0f}s)', flush=True)
    return 'five attacks and races'


def _reload(sale):
    from Lightning.models import LightningSale
    return LightningSale.objects.get(pk=sale.pk)


def own_item_on_the_lock(world):
    """A buyer elsewhere puts the same asset on the lock first, to hide the seller's from the seller."""
    from Lightning import buyer, chain, offers, seller
    if world.node.asset(world.buyer.address, ASSET) < 3:
        world.send_asset(world.operator, world.buyer, ASSET, 3)
    world.send_evr(world.operator, world.buyer, Decimal(5))
    world.mine()
    listing = listing_for(world)
    order = buyer._new_purchase(world.buyer.user, offers.offer_content(listing), 3)
    sale = seller.accept_order(listing, offers.parse_request(offers.request_message(order)), 'aa' * 32)
    decoy = chain.build_funding(world.buyer.user, sale.lock_address, ASSET, 3, 1)
    chain.submit(decoy['signed'])
    world.mine()
    payment = world.lightning.pay(sale.invoice)
    held(world, sale)
    until(sale, 'locked')
    world.mine()
    for txid in (decoy['txid'], sale.funding_txid):
        funding = chain.read_funding(txid, sale.lock_address, ASSET, 3, 1)
        chain.submit(chain.build_collect(
            funding, ASSET, 3, seller.script_of(order), order.lock_key, order.preimage, order.destination,
        )['signed'])
    until(sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the seller was not paid')
    world.mine()


def paid_while_cancelling(world):
    """The payment arrives, and the worker comes by, exactly while the buyer cancels."""
    from Lightning import buyer, lnd, seller
    before = amounts(world)
    purchase = buy(world, listing_for(world), 2)
    cancel, payments = lnd.LndClient.cancel, []

    def pay_first(client, payment_hash):
        if not payments:
            payments.append(world.lightning.pay(purchase.invoice))
            held(world, purchase.sale)
            seller.step_sale(_reload(purchase.sale))
        return cancel(client, payment_hash)

    with patch.object(lnd.LndClient, 'cancel', pay_first):
        buyer.cancel(purchase)
    for _round in range(3):
        work()
        world.mine()
    check(payments[0].result()['status'] == 'FAILED', 'the payment did not go back')
    check(amounts(world) == before, 'the asset was sent for a payment that went back')
    check(_reload(purchase.sale).status == 'cancelled', _reload(purchase.sale).status)


def slow_worker(world):
    """A worker takes so long that another one takes over. The asset is still sent once."""
    from django.utils import timezone
    from Lightning import chain, seller
    from Lightning.errors import LightningError
    from Lightning.models import LightningSale
    before = amounts(world)
    purchase = buy(world, listing_for(world), 2)
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    build, built = chain.build_funding, []

    def slow(*args, **options):
        result = build(*args, **options)
        if not built:
            built.append(result)
            LightningSale.objects.filter(pk=purchase.sale_id).update(busy_until=timezone.now() - timedelta(seconds=1))
            seller.step_sale(_reload(purchase.sale))
        return result

    try:
        with patch.object(chain, 'build_funding', slow):
            seller.step_sale(purchase.sale)
        raise AssertionError('the slow worker went on')
    except LightningError:
        pass
    until(purchase, 'completed', world)
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
    after = amounts(world)
    check((before[0] - after[0], after[1] - before[1]) == (2, 2), f'the asset went from {before} to {after}')


def two_sales_at_once(world):
    """Two sales choose the same coins. The network takes one, and the other is made again."""
    from Lightning import chain, seller
    listing, purchases = listing_for(world), []
    for quantity in (2, 3):
        listing.refresh_from_db()
        purchases.append(buy(world, listing, quantity))
    payments = [world.lightning.pay(purchase.invoice) for purchase in purchases]
    for purchase in purchases:
        held(world, purchase.sale)
    first, second = (purchase.sale for purchase in purchases)
    build, built = chain.build_funding, []

    def cross(*args, **options):
        result = build(*args, **options)
        if not built:
            built.append(result)
            seller.step_sale(_reload(second))
        return result

    with patch.object(chain, 'build_funding', cross):
        seller.step_sale(first)
    check(built[0]['txid'] != _reload(second).funding_txid, 'both sales sent the same')
    for purchase, payment in zip(purchases, payments):
        until(purchase, 'completed', world)
        check(payment.result()['status'] == 'SUCCEEDED', 'a payment was not kept')


def seller_changes_node(world):
    """The seller connects another Lightning node during a sale. The payment is still kept on the old one."""
    from Lightning import lnd
    purchase = buy(world, listing_for(world), 2)
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    with patch.object(lnd, 'node_for', return_value=lnd.LndClient('https://127.0.0.1:1', 'ab' * 30, '', True)):
        until(purchase, 'completed', world)
        until(purchase.sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
