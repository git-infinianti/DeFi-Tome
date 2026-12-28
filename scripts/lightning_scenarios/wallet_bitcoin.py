"""Test bitcoin in a person's wallet, with a light node like the one that setup_lightning.py installs."""
import time

from e2e_regtest import check
from setup_lightning import WALLET_CALLS

from lightning_scenarios.lightning_network import LightningNode


def run(world):
    from django.conf import settings
    from django.core.cache import cache
    network = world.lightning
    names = ('LIGHTNING_LND_URL', 'LIGHTNING_LND_CERT', 'LIGHTNING_LND_WALLET_MACAROON')
    kept = {name: getattr(settings, name) for name in names}
    node = LightningNode(network, 'light', is_light=True)
    node.start()
    try:
        settings.LIGHTNING_LND_URL, settings.LIGHTNING_LND_CERT = node.url, str(node.certificate_path)
        settings.LIGHTNING_LND_WALLET_MACAROON = node.bake(*(f'uri:{call}' for call in WALLET_CALLS))
        cache.clear()
        _payments(world, node)
    finally:
        for name, value in kept.items():
            setattr(settings, name, value)
        node.process.terminate()
        node.process.wait(timeout=20)
    return 'received, sent, moved to the node and used for a channel'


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
