"""Whole sales: through the pages, over a relay, and everything that can go wrong on the way.

Payments are real Lightning payments on a private network, and assets move on a private
Evrmore node. Results are read from the nodes, not from the site.
"""
import re
import time
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, check

ASSET = 'APPLES'


def run(world):
    for scenario in (
        bought_through_the_pages, never_paid, cancelled, seller_spent_the_rest, seller_ran_out, never_collected,
        site_was_off, lost_answer, site_changed_network, bought_over_a_relay, taken_down, wrong_orders,
    ):
        started = time.monotonic()
        scenario(world)
        print(f'      {scenario.__name__} ({time.monotonic() - started:.0f}s)', flush=True)
    return 'twelve whole trades'


# ---------- Helpers ----------

def listing_for(world, **options):
    from Lightning import seller
    listing = seller.create_listing(world.operator.user, ASSET, 1000, 1, 50, **options)
    world.mine()  # it can be sold once it has arrived at the address of the offer
    return listing


def owned(world, account, asset=ASSET):
    """What someone has in their wallet, and what the site holds for their offers."""
    from DeFi.models import OfferHold
    addresses = [hold.vault.address for hold in OfferHold.objects.filter(user=account.user).select_related('vault')]
    return sum(world.node.asset(address, asset) for address in (account.address, *addresses))


def amounts(world):
    return owned(world, world.operator), owned(world, world.buyer)


def work():
    from django.core.cache import cache

    from DeFi.models import OfferHold
    from Lightning import worker
    cache.delete('lightning-read-offers')
    cache.delete_many([f'offer-hold-{pk}' for pk in OfferHold.objects.values_list('pk', flat=True)])
    worker.run_once()


def until(record, status, world=None, timeout=30):
    """Let the background worker work until a trade gets somewhere."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        work()
        record.refresh_from_db()
        if record.status == status:
            return record
        if world:
            world.mine()
        time.sleep(0.3)
    raise AssertionError(f'{record} is {record.status} instead of {status}: {record.error}')


def held(world, sale):
    """Wait until the seller's Lightning node holds the payment."""
    from Lightning import lnd
    node, deadline = lnd.node_for(world.operator.user), time.monotonic() + 20
    while time.monotonic() < deadline:
        if node.lookup(sale.payment_hash).state == 'ACCEPTED':
            return node
        time.sleep(0.2)
    raise AssertionError('the payment did not arrive')


def buy(world, listing, quantity):
    from Lightning import buyer
    return buyer.buy_listing(world.buyer.user, listing, quantity)


# ---------- Trades ----------

def bought_through_the_pages(world):
    from django.urls import reverse
    from Lightning.models import LightningListing, LightningPurchase
    form = {
        'asset': ASSET, 'price_sats': '1000', 'total': '50', 'min_quantity': '1', 'max_quantity': '50',
        'note': 'Fresh',
    }
    response = world.client(world.operator).post(reverse('lightning_sell'), form)
    listing = LightningListing.objects.first()
    check(response.status_code == 302 and listing, f'the listing was not made: {response.status_code}')
    world.mine()
    vault = listing.hold.vault.address
    check((world.node.asset(vault, ASSET), world.node.evr(vault)) == (50, 1), 'the site does not hold the offer')
    client, before = world.client(world.buyer), amounts(world)
    page = reverse('lightning_offer', args=[listing.token])
    check('1,002 sats' in client.get(page).content.decode(), 'the page shows another price')
    response = client.post(page, {'quantity': '7'})
    purchase = LightningPurchase.objects.first()
    check(purchase and response.url == reverse('lightning_purchase', args=[purchase.token]), 'nothing was bought')
    check(purchase.sats == 7002, f'the price is {purchase.sats}')
    check('data:image' in client.get(response.url).content.decode(), 'the page has no code to scan')

    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    status = reverse('lightning_purchase_status', args=[purchase.token])
    evr_before = world.node.evr(world.buyer.address)
    check(client.post(status).json()['is_open'], 'the purchase ended too early')
    purchase.refresh_from_db()
    check(purchase.status == 'locked' and not payment.is_done, 'the secret was shown before the asset was in a block')
    world.mine(2)
    check(client.post(status).json()['is_open'], 'the purchase ended too early')
    purchase.refresh_from_db()
    check(purchase.status == 'locked' and not payment.is_done, 'the secret was shown after two blocks')
    world.mine()
    client.post(status)
    world.mine()
    check(not client.post(status).json()['is_open'], 'the purchase did not finish')
    purchase.refresh_from_db()
    check(purchase.status == 'completed', f'the purchase is {purchase.status}')
    until(purchase.sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
    after = amounts(world)
    check((before[0] - after[0], after[1] - before[1]) == (7, 7), f'the asset went from {before} to {after}')
    gained = world.node.evr(world.buyer.address) - evr_before
    check(gained == 0, f'{gained} EVR came along')
    left = world.node.evr(vault)
    check(Decimal('0.9') < left < 1, f'{left} EVR is held for the next sale')
    listing.refresh_from_db()
    check(listing.is_active and listing.offer_id != purchase.offer_id, 'the listing did not get a new offer')
    check(not re.search(purchase.preimage, client.get(response.url).content.decode()), 'the page shows the secret')


def never_paid(world):
    from datetime import timedelta

    from django.utils import timezone
    from Lightning.models import LightningSale
    before = amounts(world)
    purchase = buy(world, listing_for(world), 2)
    LightningSale.objects.filter(pk=purchase.sale_id).update(invoice_expires_at=timezone.now() - timedelta(minutes=2))
    until(purchase, 'expired')
    purchase.sale.refresh_from_db()
    check(purchase.sale.status == 'cancelled' and amounts(world) == before, 'an unpaid sale moved something')
    check(world.lightning.pay(purchase.invoice).result()['status'] == 'FAILED', 'a cancelled invoice was paid')


def cancelled(world):
    from Lightning import buyer
    from Lightning.errors import LightningError
    purchase = buy(world, listing_for(world), 2)
    buyer.cancel(purchase)
    check(purchase.status == 'expired', 'the purchase was not cancelled')
    check(world.lightning.pay(purchase.invoice).result()['status'] == 'FAILED', 'a cancelled invoice was paid')
    purchase = buy(world, listing_for(world), 2)
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    try:
        buyer.cancel(purchase)
        raise AssertionError('a paid purchase was cancelled')
    except LightningError:
        pass
    until(purchase, 'completed', world)
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')


def seller_spent_the_rest(world):
    """The seller sends everything in their wallet elsewhere. What is up for sale is still delivered."""
    purchase = buy(world, listing_for(world), 5)
    everything = world.node.asset(world.operator.address, ASSET)
    world.send_asset(world.operator, world.other, ASSET, everything)
    world.mine()
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    until(purchase, 'completed', world)
    until(purchase.sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
    world.send_evr(world.operator, world.other, Decimal(5))
    world.mine()
    world.send_asset(world.other, world.operator, ASSET, everything)
    world.mine()


def taken_down(world):
    """One is sold, another is on its way when the offer ends. What is left comes back, less only the fees."""
    from DeFi.models import OfferHold
    from Lightning import buyer, seller
    from Lightning.models import LightningListing

    def cleared(holds):
        deadline = time.monotonic() + 30
        while holds.exclude(status='closed').exists():
            check(time.monotonic() < deadline, 'an offer was not cleared')
            work()
            world.mine()

    LightningListing.objects.update(status='ended')
    cleared(OfferHold.objects.all())
    node, home = world.node, world.operator.address
    start = node.asset(home, ASSET), node.evr(home), node.evr(world.buyer.address)
    listing = listing_for(world, total=60)
    sold = buy(world, listing, 3)
    payments = [world.lightning.pay(sold.invoice)]
    held(world, sold.sale)
    until(sold, 'completed', world)
    until(sold.sale, 'completed')
    world.mine()
    listing.refresh_from_db()
    late = buy(world, listing, 2)
    payments.append(world.lightning.pay(late.invoice))
    held(world, late.sale)
    listing.refresh_from_db()
    with patch.object(buyer, 'step_purchase'):
        until(late.sale, 'locked')
        seller.end_listing(listing)
        work()
        check(OfferHold.objects.get(pk=listing.hold_id).status == 'open', 'taken down in the middle of a sale')
        world.mine(112)
        until(late.sale, 'refunding')
        world.mine(3)
        until(late.sale, 'refunded')
    check([payment.result()['status'] for payment in payments] == ['SUCCEEDED', 'FAILED'], 'wrong payments were kept')
    until(late, 'expired')
    cleared(OfferHold.objects.filter(pk=listing.hold_id))
    vault = listing.hold.vault.address
    check(node.asset(vault, ASSET) == node.evr(vault) == 0, 'something was left at the address of the offer')
    check(start[0] - node.asset(home, ASSET) == 3, 'the rest did not come back')
    paid = start[1] - node.evr(home)
    check(0 < paid < Decimal('0.3'), f'the offer cost the seller {paid} EVR')
    check(node.evr(world.buyer.address) == start[2], 'the EVR went to the buyer')
    print(f'      selling once, a refund and taking it down cost {paid} EVR', flush=True)


def seller_ran_out(world):
    """An offer from before the site held them: the seller sends the asset elsewhere before the payment."""
    from datetime import timedelta

    from django.utils import timezone
    from Lightning.models import LightningListing, LightningSale
    listing = listing_for(world)
    LightningListing.objects.filter(pk=listing.pk).update(hold=None)
    for _round in range(2):
        work()
        world.mine()
    listing.refresh_from_db()
    purchase = buy(world, listing, 5)
    everything = world.node.asset(world.operator.address, ASSET)
    world.send_asset(world.operator, world.other, ASSET, everything)
    world.mine()
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    work()
    purchase.sale.refresh_from_db()
    check(purchase.sale.status == 'waiting', 'it gave up at once')
    LightningSale.objects.filter(pk=purchase.sale_id).update(invoice_expires_at=timezone.now() - timedelta(minutes=20))
    until(purchase, 'expired')
    check(payment.result()['status'] == 'FAILED', 'the payment did not go back')
    world.send_evr(world.operator, world.other, Decimal(5))
    world.mine()
    world.send_asset(world.other, world.operator, ASSET, everything)
    world.mine()


def never_collected(world):
    """The buyer pays and then does nothing. The asset and the payment both go back."""
    from Lightning import buyer
    before = amounts(world)
    purchase = buy(world, listing_for(world), 3)
    sale = purchase.sale
    payment = world.lightning.pay(purchase.invoice)
    held(world, sale)
    with patch.object(buyer, 'step_purchase'):
        until(sale, 'locked')
        world.mine(100)
        work()
        sale.refresh_from_db()
        check(sale.status == 'locked', 'it was taken back before the grace period')
        world.mine(12)
        until(sale, 'refunding')
        check(not payment.is_done, 'the payment went back before the asset did')
        world.mine(2)
        work()
        check(not payment.is_done, 'the payment went back after two blocks')
        world.mine()
        until(sale, 'refunded')
    check(payment.result()['status'] == 'FAILED', 'the payment did not go back')
    check(amounts(world) == before, 'the asset did not come back')
    until(purchase, 'expired')


def site_was_off(world):
    """The asset is sent, but the site stops before it hears about it, and again while collecting."""
    from Lightning import chain, seller
    from Wallet.rpc import BroadcastUncertain
    before = amounts(world)
    purchase = buy(world, listing_for(world), 4)
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    sent = chain.submit

    def send_and_stop(signed):
        sent(signed)
        raise BroadcastUncertain('stopped')

    with patch.object(chain, 'submit', side_effect=BroadcastUncertain('never sent')):
        work()
    purchase.sale.refresh_from_db()
    first = purchase.sale.funding_txid
    check(purchase.sale.status == 'sending' and first, 'the transaction was not saved')
    with patch.object(chain, 'submit', side_effect=send_and_stop):
        for _round in range(4):
            work()
            world.mine()
    purchase.refresh_from_db()
    check(purchase.funding_txid == first, 'the asset was sent twice')
    with patch.object(seller, '_node', side_effect=seller.LightningError('the Lightning node is off')):
        work()
        purchase.sale.refresh_from_db()
    until(purchase, 'completed', world)
    until(purchase.sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
    after = amounts(world)
    check((before[0] - after[0], after[1] - before[1]) == (4, 4), 'another amount moved')


def lost_answer(world):
    """The Lightning node is away exactly when the secret appears. The seller is paid when it is back."""
    from Lightning import lnd
    purchase = buy(world, listing_for(world), 1)
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    work()
    world.mine(3)
    with patch.object(lnd.LndClient, '_call', side_effect=lnd.LndUnavailable('away')):
        work()
        world.mine()
        work()
        purchase.refresh_from_db()
        purchase.sale.refresh_from_db()
        check((purchase.status, purchase.sale.status) == ('completed', 'settling'),
              f'purchase {purchase.status}, sale {purchase.sale.status}')
    until(purchase.sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')


def site_changed_network(world):
    """The site goes to the other network during a sale. The sale is still finished on its own."""
    from Lightning import market
    from Lightning.models import LightningListing
    from Settings.networks import set_site_network
    from Tome.rpc_client import using_network_mode
    before = amounts(world)
    purchase = buy(world, listing_for(world), 2)
    payment = world.lightning.pay(purchase.invoice)
    held(world, purchase.sale)
    other = {'testnet': 'mainnet', 'mainnet': 'testnet'}[MODE]
    set_site_network(other)
    try:
        with using_network_mode(other):
            check(not LightningListing.objects.here().exists(), 'an offer went to the other network')
            check(not market.for_sale(world.buyer.user), 'the market shows offers of the other network')
            until(purchase, 'completed', world)
            until(purchase.sale, 'completed')
    finally:
        set_site_network(MODE)
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
    after = amounts(world)
    check((before[0] - after[0], after[1] - before[1]) == (2, 2), 'another amount moved')


def bought_over_a_relay(world):
    """Seller and buyer only know each other through a relay."""
    from django.conf import settings
    from Lightning import buyer, seller, worker
    from Lightning.models import LightningListing, LightningSale, SharedOffer

    from lightning_scenarios.relay import Relay
    relay, settings.EVRLIGHT_RELAYS = Relay(), []
    settings.EVRLIGHT_RELAYS = [relay.url]
    try:
        before = amounts(world)
        LightningListing.objects.update(status='ended')
        listing = listing_for(world, is_shared=True)
        work()
        offers = [event for event in relay.events if event['kind'] == 10042]
        check(len(offers) == 1, f'{len(offers)} offers were published')
        # This site leaves out its own offers, so read them the way another site would.
        worker.remember_offers(offers, set())
        purchase = buyer.buy_shared(world.buyer.user, SharedOffer.objects.get(), 6)
        check(purchase.sale is None, 'the buyer took a short cut')
        until(purchase, 'waiting')
        sale = LightningSale.objects.get(payment_hash=purchase.payment_hash)
        payment = world.lightning.pay(purchase.invoice)
        held(world, sale)
        until(purchase, 'completed', world)
        until(sale, 'completed')
        check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
        after = amounts(world)
        check((before[0] - after[0], after[1] - before[1]) == (6, 6), 'another amount moved')
        seen = str(relay.events)
        for secret in (purchase.payment_hash, purchase.preimage, purchase.destination, purchase.invoice,
                       purchase.lock_key, sale.refund_key, listing.nostr_key):
            check(secret not in seen, 'the relay saw something private')
        # The old offer is used up, and a second buyer hears why.
        again = buyer.buy_shared(world.buyer.user, SharedOffer.objects.get(), 6)
        until(again, 'failed')
        check('ahead of you' in again.error, again.error)
        seller.end_listing(listing)
        work()
        check({5, 30042} <= {event['kind'] for event in relay.events}, 'the offer was not withdrawn')
    finally:
        settings.EVRLIGHT_RELAYS = []
        relay.shutdown()
        relay.server_close()


def wrong_orders(world):
    """Orders a stranger could send to get something for nothing."""
    from Lightning import buyer, offers, seller
    from Lightning.errors import LightningError
    listing = listing_for(world)

    def order(**changes):
        made = buyer._new_purchase(world.buyer.user, offers.offer_content(listing), 2)
        return {**offers.parse_request(offers.request_message(made)), **changes}

    good = order()
    other = order()
    for wrong in (
        order(script_address=other['script_address']), order(hash=other['hash']), order(timelock=good['timelock'] + 500),
        order(asset_amount=51), order(asset_amount=0), order(offer_id='0' * 64),
    ):
        try:
            seller.accept_order(listing, wrong)
        except LightningError:
            continue
        raise AssertionError(f'a wrong order was accepted: {wrong}')
    seller.accept_order(listing, good)
    try:
        seller.accept_order(listing, good)
        raise AssertionError('one order made two sales')
    except LightningError:
        pass
