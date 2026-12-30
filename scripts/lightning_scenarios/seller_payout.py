"""A whole sale by someone without a Lightning node, from their listing to the bitcoin in their wallet.

Everything goes through the pages. The asset, the payment and the payout are read from the nodes.
"""
import re
import time
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import check
from setup_lightning import PAYOUT_CALLS, WALLET_CALLS

from lightning_scenarios.trades import ASSET, until


def run(world):
    from django.conf import settings
    from django.core.cache import cache
    from Lightning import lnd
    node = world.lightning.seller
    names = tuple(lnd.setting_name(name) for name in ('WALLET_MACAROON', 'PAYOUT_MACAROON'))
    kept = {name: getattr(settings, name) for name in names}
    for name, calls in zip(names, (WALLET_CALLS, PAYOUT_CALLS)):
        setattr(settings, name, node.bake(*(f'uri:{call}' for call in calls)))
    cache.clear()
    try:
        _not_collected(world, _list(world))
        _sold_and_paid_out(world, _list(world), node)
    finally:
        for name, value in kept.items():
            setattr(settings, name, value)
    return 'an ordinary seller was paid in their own wallet'


def _list(world):
    from django.urls import reverse
    from Lightning.models import LightningListing
    check(not world.seller.user.is_staff, 'the seller is staff')
    client, url = world.client(world.seller), reverse('lightning_sell')
    check('This site receives it and holds it for you' in client.get(url).content.decode(), 'no form for the seller')
    response = client.post(url, {
        'asset': ASSET, 'price_sats': '1000', 'min_quantity': '1', 'max_quantity': '50', 'note': '',
    })
    listing = LightningListing.objects.filter(seller=world.seller.user).first()
    check(response.status_code == 302 and listing, f'the listing was not made: {response.status_code}')
    return listing


def _buy(world, listing, quantity):
    from django.urls import reverse
    from Lightning import lnd
    from Lightning.models import LightningPurchase
    world.client(world.buyer).post(reverse('lightning_offer', args=[listing.token]), {'quantity': str(quantity)})
    purchase = LightningPurchase.objects.first()
    check(purchase and purchase.sale.listing_id == listing.pk, 'nothing was bought')
    check(purchase.sale.is_held_by_site, 'the site does not owe this to the seller')
    payment = world.lightning.pay(purchase.invoice)
    node, deadline = lnd.node_for(world.seller.user), time.monotonic() + 20
    while node.lookup(purchase.payment_hash).state != 'ACCEPTED':
        check(time.monotonic() < deadline, 'the payment did not arrive')
        time.sleep(0.2)
    return purchase, payment


def _not_collected(world, listing):
    """Asset and payment go back, so nothing may be owed."""
    from Lightning import buyer, earnings
    before = world.node.asset(world.seller.address, ASSET)
    purchase, payment = _buy(world, listing, 3)
    with patch.object(buyer, 'step_purchase'):
        until(purchase.sale, 'locked')
        world.mine(112)
        until(purchase.sale, 'refunding')
        world.mine(3)
        until(purchase.sale, 'refunded')
    check(payment.result()['status'] == 'FAILED', 'the payment did not go back')
    check(world.node.asset(world.seller.address, ASSET) == before, 'the asset did not come back')
    check(earnings.balance(world.seller.user) == earnings.owed() == 0, 'something is owed for a failed sale')
    until(purchase, 'expired')


def _sold_and_paid_out(world, listing, node):
    from django.urls import reverse
    from Lightning import bitcoin, earnings
    from Lightning.models import Payout
    network, person, client = world.lightning, world.seller.user, world.client(world.seller)
    before = [world.node.asset(someone.address, ASSET) for someone in (world.seller, world.buyer)]
    evr, sellers_evr = world.node.evr(world.buyer.address), world.node.evr(world.seller.address)
    purchase, payment = _buy(world, listing, 7)
    check(earnings.balance(person) == 0, 'the seller is owed bitcoin before the buyer has the asset')
    until(purchase, 'completed', world)
    until(purchase.sale, 'completed')
    check(payment.result()['status'] == 'SUCCEEDED', 'the payment was not kept')
    after = [world.node.asset(someone.address, ASSET) for someone in (world.seller, world.buyer)]
    check((before[0] - after[0], after[1] - before[1]) == (7, 7), f'the asset went from {before} to {after}')
    check(Decimal('0.9') < world.node.evr(world.buyer.address) - evr < 1, 'the EVR did not come along')
    costs = sellers_evr - world.node.evr(world.seller.address), 1 - (world.node.evr(world.buyer.address) - evr)

    page, move = reverse('my_swap_history'), reverse('lightning_payout')
    check('<strong>6,931</strong> sats' in client.get(page).content.decode(), 'the page shows another balance')
    # Nobody else can move it. The site has no coins outside its channel yet, so nor can the seller.
    world.client(world.buyer).post(move, {'fee': '100000'})
    client.post(move, {'fee': '100000'})
    check(not Payout.objects.exists() and earnings.balance(person) == 6931, 'the balance changed')

    address = node.cli('newaddress', 'p2wkh')['address']
    network.buyer.cli('sendcoins', '--force', f'--addr={address}', '--amt=50000')
    network.mine()
    until_coins = time.monotonic() + 20
    while int(node.cli('walletbalance')['confirmed_balance']) < 50_000:
        check(time.monotonic() < until_coins, "the site's node did not get its coins")
        time.sleep(0.2)
    fee = re.search(r'name="fee" value="(\d+)"', client.get(page).content.decode())
    check(fee, 'the page does not show the network fee')
    client.post(move)
    check(not Payout.objects.exists(), 'paid out without a fee that the seller agreed to')
    for _twice in range(2):
        client.post(move, {'fee': fee[1]})
    payout = Payout.objects.get()
    check(payout.status == Payout.SENT and payout.sats == 6931, f'{payout}: {payout.error}')
    network.mine()
    # Read from the Bitcoin node, not from the site.
    found = network.bitcoin_rpc('getrawtransaction', payout.txid, 1)
    check(f'"{bitcoin.derive(person, "regtest")[0]}"' in found, "the payout did not go to the seller's own address")
    deadline = time.monotonic() + 20
    while bitcoin.overview(person).ready_sats != payout.arrives:
        check(time.monotonic() < deadline, 'the payout did not arrive in the wallet')
        time.sleep(0.2)
    check(earnings.balance(person) == earnings.owed() == 0, 'something is still owed')
    print(f'      seller paid {costs[0]} EVR, collecting cost the buyer {costs[1]} EVR', flush=True)
    print(f'      7002 sats sold, 71 for the site, {payout.fee_sats} network fee, {payout.arrives} in the wallet', flush=True)
