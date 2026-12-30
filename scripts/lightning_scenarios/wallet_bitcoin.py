"""Bitcoin in a person's wallet, and payouts to sellers.

The site's node is a light one, like the one that setup_lightning.py installs.
"""
import json
import threading
import time
from decimal import Decimal
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from e2e_regtest import MODE, check
from setup_lightning import PAYOUT_CALLS, PERMISSIONS, WALLET_CALLS

from lightning_scenarios.lightning_network import LightningNode


class FeeSource(HTTPServer):
    """What setup_lightning.py lets a mainnet node ask for network fees, on this computer. rate is in sats per byte."""
    rate = 9

    def __init__(self):
        super().__init__(('127.0.0.1', 0), _Fees)
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Fees(BaseHTTPRequestHandler):
    def do_GET(self):
        answer = json.dumps({'fee_by_block_target': {str(blocks): self.server.rate * 1000 for blocks in (2, 6, 144)}})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(answer.encode())

    def log_message(self, *_args):
        pass


def run(world):
    from django.conf import settings
    from django.core.cache import cache
    from Lightning import lnd
    network, fees = world.lightning, FeeSource()
    names = [lnd.setting_name(name) for name in ('URL', 'CERT', 'MACAROON', 'WALLET_MACAROON', 'PAYOUT_MACAROON')]
    kept = {name: getattr(settings, name) for name in names}
    node = LightningNode(network, 'light', is_light=True)
    node.fee_url = f'http://127.0.0.1:{fees.server_port}/'
    node.start()
    try:
        for name, value in zip(names, (
            node.url, str(node.certificate_path), node.bake(*(':'.join(permission) for permission in PERMISSIONS)),
            node.bake(*(f'uri:{call}' for call in WALLET_CALLS)), node.bake(*(f'uri:{call}' for call in PAYOUT_CALLS)),
        )):
            setattr(settings, name, value)
        cache.clear()
        _payments(world, node)
        _payouts(world, node)
        if MODE == 'mainnet':
            _too_expensive(world, fees)
    finally:
        for name, value in kept.items():
            setattr(settings, name, value)
        node.process.terminate()
        node.process.wait(timeout=20)
        fees.shutdown()
        fees.server_close()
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
    rate = bitcoin.current_fee_rate()
    check(rate == (FeeSource.rate if MODE == 'mainnet' else bitcoin.TEST_FEE_RATE), f'the fee rate is {rate}')
    shown = client.get(page).content.decode()
    check(f'name="fee_rate" value="{rate}"' in shown, 'the page does not show the network fee')
    form = {'address': outside, 'sats': '70000', 'form_id': 'one', 'confirm_password': 'e2e-only', 'fee_rate': rate}
    refused(bitcoin.send, person, outside, 70_000, rate - 1)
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
    size = (30_000 - left) / rate
    check(200 < size < 260, f'{left} sats are left at {rate} per byte')
    rows = bitcoin.history(person)
    check([row['sats'] for row in rows] == [left - 100_000, 40_000, 60_000], f'the history says {rows}')
    refused(bitcoin.send, person, outside, left)
    refused(bitcoin.send, person, outside, 100)
    refused(bitcoin.send, person, 'bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu', 1000)
    refused(bitcoin.send, person, 'tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx', 1000)
    refused(bitcoin.send, person, addresses[0], 1000)
    refused(bitcoin.send_to_node, person, 1000)
    check(sats(staff) == (90_000, 0), 'someone else paid')

    old = network.buyer.cli('newaddress', 'np2wkh')['address']
    _txid, arrives = bitcoin.send(person, old, None)
    network.mine()
    _until(lambda: sats(person), (0, 0), 'everything sent')
    check(left - 200 * rate < arrives < left, f'{arrives} of {left} arrived')

    # The site's key cannot spend what is on the node.
    bitcoin.send_to_node(staff, None)
    network.mine()
    _until(lambda: bitcoin.node_funds(staff)[0] > 87_000, True, 'moved to the node')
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
        earnings._choose(lnd.wallet_node(), 25_000, bitcoin.current_fee_rate())
        raise AssertionError('paid out coins that the node has to keep')
    except lnd.LightningError as exc:
        check(str(exc) == earnings.SHORT_OF_COINS, str(exc))
    address = node.cli('newaddress', 'p2wkh')['address']
    for _twice in range(2):
        network.buyer.cli('sendcoins', '--force', f'--addr={address}', '--amt=50000')
        network.mine()
    _until(lambda: len(lnd.wallet_node().own_coins()) >= 3, True, 'coins for payouts')

    before = all_coins()
    most = 200 * bitcoin.current_fee_rate()
    payout = earnings.pay_out(person, most)
    check(payout.status == Payout.SENT, payout.error)
    network.mine()
    _until(seller_has, payout.arrives, 'the payout')
    cost = before - all_coins()
    check(5000 - 20 <= cost <= 5000, f'the payout cost the node {cost} sats')

    # The answer gets lost, although the payment went out.
    sold(2, 6000)
    publish = lnd.LndClient.publish

    def lose_answer(*args):
        publish(*args)
        raise lnd.LndUnavailable('No answer.')

    with patch.object(lnd.LndClient, 'publish', lose_answer):
        second = earnings.pay_out(person, most)
    check(second.status == Payout.SENDING, 'a lost answer counts as sent')
    # Sending the same transaction again changes nothing.
    try:
        publish(lnd.wallet_node(), bytes.fromhex(second.raw_tx))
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


def _too_expensive(world, fees):
    """Fees far above the usual stop a payment, and never surprise anyone."""
    from Lightning import bitcoin
    from Lightning.errors import LightningError
    outside = world.lightning.buyer.cli('newaddress', 'p2wkh')['address']
    before, fees.rate = bitcoin.overview(world.other.user).ready_sats, 500
    for agreed in (None, 10_000):
        try:
            bitcoin.send(world.other.user, outside, 1000, agreed)
            raise AssertionError('sent at 500 sats per byte')
        except LightningError as exc:
            check('unusually high' in str(exc), str(exc))
    page = world.client(world.other).get('/lightning/wallet/')
    check(page.status_code == 200 and 'unusually high' in page.content.decode(), 'the page does not say why')
    check(bitcoin.overview(world.other.user).ready_sats == before, 'something was sent')
