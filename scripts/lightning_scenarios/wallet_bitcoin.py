"""Test bitcoin in a person's wallet, and payouts to sellers.

The site's node is a light one, like the one that setup_lightning.py installs.
"""
import time
from decimal import Decimal
from hashlib import sha256
from unittest.mock import patch

from e2e_regtest import check
from setup_lightning import PAYOUT_CALLS, PERMISSIONS, WALLET_CALLS

from lightning_scenarios.lightning_network import LightningNode


def run(world):
    from django.conf import settings
    from django.core.cache import cache
    network = world.lightning
    names = ('LIGHTNING_LND_URL', 'LIGHTNING_LND_CERT', 'LIGHTNING_LND_WALLET_MACAROON',
             'LIGHTNING_LND_MACAROON', 'LIGHTNING_LND_PAYOUT_MACAROON')
    kept = {name: getattr(settings, name) for name in names}
    node = LightningNode(network, 'light', is_light=True)
    node.start()
    try:
        settings.LIGHTNING_LND_URL, settings.LIGHTNING_LND_CERT = node.url, str(node.certificate_path)
        settings.LIGHTNING_LND_WALLET_MACAROON = node.bake(*(f'uri:{call}' for call in WALLET_CALLS))
        settings.LIGHTNING_LND_MACAROON = node.bake(*(':'.join(permission) for permission in PERMISSIONS))
        settings.LIGHTNING_LND_PAYOUT_MACAROON = node.bake(*(f'uri:{call}' for call in PAYOUT_CALLS))
        cache.clear()
        _payments(world, node)
        _payouts(world, node)
    finally:
        for name, value in kept.items():
            setattr(settings, name, value)
        node.process.terminate()
        node.process.wait(timeout=20)
    return 'received, sent, moved to the node and used for a channel; sellers paid out'


def _until(read, wanted, what):
    deadline, found = time.monotonic() + 30, None
    while time.monotonic() < deadline:
        found = read()
        if found == wanted:
            return
        time.sleep(0.3)
    raise AssertionError(f'{what}: {found} instead of {wanted}')


def _payments(world, node):
    from django.urls import reverse
    from Lightning import bitcoin, lnd
    from Lightning.errors import LightningError
    network, person, staff = world.lightning, world.buyer.user, world.operator.user
    _until(lambda: bitcoin.overview(person).is_synced, True, 'catching up')

    def sats(user):
        overview = bitcoin.overview(user)
        return overview.ready_sats, overview.coming_sats

    def refused(function, *args):
        try:
            function(*args)
        except LightningError:
            return
        raise AssertionError(f'{function.__name__}{args[1:]} was not refused')

    addresses = [bitcoin.overview(user).address for user in (person, staff)]
    check(addresses[0] != addresses[1], 'two people share an address')
    for address, amount in ((addresses[0], 60_000), (addresses[0], 40_000), (addresses[1], 90_000)):
        network.buyer.cli('sendcoins', '--force', f'--addr={address}', f'--amt={amount}')
        network.mine()
    _until(lambda: sats(person), (100_000, 0), 'received')
    _until(lambda: sats(staff), (90_000, 0), 'received by staff')

    # Out: needs both coins, and the change comes home.
    outside = network.buyer.cli('newaddress', 'p2tr')['address']
    client, page = world.client(world.buyer), reverse('lightning_bitcoin')
    form = {'address': outside, 'sats': '70000', 'form_id': 'one', 'confirm_password': 'e2e-only'}
    for _twice in range(2):
        response = client.post(page, form)
        check(response.status_code == 302, f'the page answered {response.status_code}')
    network.mine()

    def arrived():
        coins = network.buyer.cli('listunspent')['utxos']
        return [int(coin['amount_sat']) for coin in coins if coin['address'] == outside]

    _until(arrived, [70_000], 'sent')
    _until(lambda: sats(person)[1], 0, 'change')
    left = sats(person)[0]
    check(29_000 < left < 30_000, f'{left} sats are left')
    rows = bitcoin.history(person)
    check([row['sats'] for row in rows] == [left - 100_000, 40_000, 60_000], f'the history says {rows}')
    refused(bitcoin.send, person, outside, left)
    refused(bitcoin.send, person, outside, 100)
    refused(bitcoin.send, person, 'bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu', 1000)
    refused(bitcoin.send, person, addresses[0], 1000)
    refused(bitcoin.send_to_node, person, 1000)
    check(sats(staff) == (90_000, 0), 'someone else paid')

    old = network.buyer.cli('newaddress', 'np2wkh')['address']
    _txid, arrives = bitcoin.send(person, old, None)
    network.mine()
    _until(lambda: sats(person), (0, 0), 'everything sent')
    check(left - 400 < arrives < left, f'{arrives} of {left} arrived')

    # The site's key cannot spend what is on the node.
    bitcoin.send_to_node(staff, None)
    network.mine()
    _until(lambda: bitcoin.node_funds(staff)[0] > 89_000, True, 'moved to the node')
    try:
        lnd.wallet_node()._call('POST', '/v1/transactions', {'addr': outside, 'amount': '1000'})
        raise AssertionError("the site's key spent the node's coins")
    except lnd.LightningError as exc:
        check('macaroon' in str(exc), str(exc))
    peer = network.seller.pubkey
    node.cli('connect', f'{peer}@127.0.0.1:{network.seller.peer}')
    node.cli('openchannel', f'--node_key={peer}', '--local_amt=60000', '--push_amt=30000', '--sat_per_vbyte=2')
    network.mine(6)
    _until(lambda: bitcoin.node_funds(staff)[1] > 25_000, True, 'room to receive')


def _payouts(world, node):
    """Bitcoin that the site's node received for a seller goes to the seller's address, and only once."""
    from Lightning import bitcoin, chain, earnings, lnd, nostr, worker
    from Lightning.models import LightningListing, LightningSale, Payout
    network, person = world.lightning, world.other.user
    own = lnd.node_for(person)
    check(lnd.is_site_node(own), 'a seller without a node does not use the one of the site')
    listing = LightningListing.objects.create(
        seller=person, asset_name='APPLES', price_sats=5000, offer_id=nostr.new_key(),
        refund_key=chain.new_key()[0], nostr_key=nostr.new_key(),
    )

    def sold(number, sats):
        # A real payment. How the asset moves is checked in trades.py.
        preimage = f'{number:064x}'
        payment_hash = sha256(bytes.fromhex(preimage)).hexdigest()
        payment = network.pay(own.add_hold_invoice(payment_hash, sats, 'test', 600, 60))
        _until(lambda: own.lookup(payment_hash).state, 'ACCEPTED', 'held')
        own.settle(preimage)
        check(payment.result()['status'] == 'SUCCEEDED', 'the payment failed')
        LightningSale.objects.create(
            listing=listing, quantity=1, sats=sats, evr_bundle=Decimal(1), asset_name='APPLES', timelock=1,
            offer_id=listing.offer_id, payment_hash=payment_hash, buyer_pubkey='02', refund_pubkey='03',
            lock_address='x', refund_key='x', status=LightningSale.COMPLETED, is_held_by_site=True,
        )

    def all_coins():
        return sum(coin.sats for coin in lnd.wallet_node().own_coins())

    def seller_has():
        return bitcoin.overview(person).ready_sats

    def has_route():
        try:
            return bool(network.buyer.cli('queryroutes', node.pubkey, 6000)['routes'])
        except RuntimeError:
            return False

    _until(has_route, True, "the buyer's way to the node")
    sold(1, 5000)
    check(earnings.owed() == earnings.balance(person) == 5000, 'the balance is wrong')
    try:
        # About 29,000 sats are outside the channel, and 10,000 have to stay there.
        earnings._choose(lnd.wallet_node(), 25_000)
        raise AssertionError('paid out coins that the node has to keep')
    except lnd.LightningError as exc:
        check(str(exc) == earnings.SHORT_OF_COINS, str(exc))
    address = node.cli('newaddress', 'p2wkh')['address']
    for _twice in range(2):
        network.buyer.cli('sendcoins', '--force', f'--addr={address}', '--amt=50000')
        network.mine()
    _until(lambda: len(lnd.wallet_node().own_coins()) >= 3, True, 'coins for payouts')

    before = all_coins()
    payout = earnings.pay_out(person)
    check(payout.status == Payout.SENT, payout.error)
    network.mine()
    _until(seller_has, payout.arrives, 'the payout')
    cost = before - all_coins()
    check(5000 - 20 <= cost <= 5000, f'the payout cost the node {cost} sats')

    # The answer gets lost, although the payment went out.
    sold(2, 6000)
    send = lnd.LndClient.send_coins

    def lose_answer(*args):
        send(*args)
        raise lnd.LndUnavailable('No answer.')

    with patch.object(lnd.LndClient, 'send_coins', lose_answer):
        second = earnings.pay_out(person)
    check(second.status == Payout.SENDING, 'a lost answer counts as sent')
    # Even without looking for it first, the network takes these coins only once.
    try:
        send(lnd.payout_node(), second.address, second.arrives, bitcoin.FEE_RATE, second.coins, second.label)
        raise AssertionError('the same payout went out twice')
    except lnd.LndRefused:
        pass
    worker.run_once()
    second.refresh_from_db()
    check(second.status == Payout.SENT and second.txid, second.error)
    network.mine()
    _until(seller_has, payout.arrives + second.arrives, 'the second payout')
    check(earnings.owed() == earnings.balance(person) == 0, 'something is still owed')
    try:
        lnd.payout_node()._call('GET', '/v1/balance/blockchain')
        raise AssertionError('the key for payouts can do more than pay')
    except lnd.LightningError as exc:
        check('macaroon' in str(exc), str(exc))
