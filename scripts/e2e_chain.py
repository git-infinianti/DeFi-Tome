#!/usr/bin/env python3
"""End-to-end checks of the Counting House, the games, clubs and gifts on a throwaway regtest node.

    python scripts/e2e_chain.py --evrmored /path/to/evrmored
    python scripts/e2e_chain.py --evrmored /path/to/evrmored --only pools,lending

Run it with evrmored from Evrmore 1.1 and from the 2.0 testnet build. Every page is used
the way a visitor would use it, and results are read from the node, not from the site.
With --mainnet the site runs as it does with real coins. See e2e_regtest.py for the node that needs.
Only IPFS is replaced, by an in-memory store that gives the same hashes.

Each module in scripts/chain_scenarios has a run(world) function.
"""
import argparse
import hashlib
import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_regtest import CheckFailed, Node, World, check, configure_django  # noqa: E402

SCENARIOS = ('core', 'tampering', 'pools', 'prices', 'lending', 'savings', 'together', 'quibloom', 'casino', 'elsewhere', 'frontier', 'district', 'guards', 'exchange', 'quibery', 'others', 'welcome', 'badges')
ROOT = 'PRACTICE'
# A plain coin with 2 decimal places and one that only comes whole.
COIN, WHOLE = 'APPLES', 'TICKETS'


class MemoryIPFS:
    """Stores files by the version 0 CID that IPFS would give small files' raw content."""

    def __init__(self):
        self.files = {}

    def upload(self, content, **_options):
        from base58 import b58encode
        content = bytes(content)
        cid = b58encode(b'\x12\x20' + hashlib.sha256(content).digest()).decode()
        self.files[cid] = content
        return SimpleNamespace(cid=cid, name='memory')

    def json(self, cid):
        return json.loads(self.files[cid])


class ChainWorld(World):
    """Three funded people: operator (staff), seller and buyer."""

    def __init__(self, node, ipfs):
        super().__init__(node)
        self.ipfs = ipfs
        self.has_tolls = False

    def post(self, account, url_name, data=None, args=(), expect=None):
        """Submit a form as someone. Returns the messages; expect must be part of one of them."""
        from django.contrib.messages import get_messages
        from django.urls import reverse
        data = dict(data or {})
        if url_name in ('open_pool', 'open_lending_market') or (
            url_name == 'manage_oracle' and data.get('action') == 'register'
        ):
            from Chain.service_fees import quote
            from Settings.networks import site_network
            from Tome.rpc_client import using_network_mode
            with using_network_mode(site_network()):
                data.setdefault('root_service_fee', quote().token)
        response = self.client(account).post(reverse(url_name, args=args), data)
        shown = [str(message) for message in get_messages(response.wsgi_request)]
        check(response.status_code in (200, 302), f'{url_name} returned HTTP {response.status_code}')
        if expect is not None:
            check(any(expect in message for message in shown), f'{url_name} said {shown}, expected "{expect}"')
        return shown

    def page(self, account, url_name, args=(), query=None):
        """Open a page as someone and return its HTML."""
        from django.urls import reverse
        response = self.client(account).get(reverse(url_name, args=args), query or {})
        check(response.status_code == 200, f'{url_name} returned HTTP {response.status_code}')
        return response.content.decode()

    def latest_action(self, kind=None):
        from Chain.models import ChainAction
        actions = ChainAction.objects.all()
        return (actions.filter(kind=kind) if kind else actions).first()

    def confirm(self, kind=None):
        """Mine a block, and check that the newest action is in it and known to be."""
        from Chain.actions import refresh_actions
        self.mine()
        refresh_actions(limit=1000)
        action = self.latest_action(kind)
        check(action.status == 'confirmed', f'{action} did not confirm: {action.error}')
        check(self.node.confirmations(action.txid) == 1, f'{action.txid} is not in the newest block')
        return action

    def set_up_house(self):
        """Issue the main asset through the site, once."""
        from Chain.issuer import get_issuer
        from Settings.networks import site_network
        network = site_network()
        if get_issuer() is None:
            self.post(self.operator, 'house_setup', {
                'root_name': ROOT, 'setup_mode': 'new', 'setup_network': network,
                'quantity': '5000000', 'units': '2', 'confirm_password': 'e2e-only',
            }, expect='being set up')
            self.confirm('setup')
            # Fund the throwaway regtest towns and actors with the same ordinary
            # currency through the actual treasury page. Keep the owner token in
            # the issuer treasury, and leave some ordinary units there too.
            issuer = get_issuer()
            self.post(self.operator, 'house_setup', {
                'setup_mode': 'distribute', 'setup_network': network, 'setup_root': ROOT,
                'quantity': '4500000', 'confirm_password': 'e2e-only',
            }, expect='on their way to your wallet')
            self.confirm('root_distribute')
            for account in (self.seller, self.buyer):
                self.send_asset(self.operator, account, issuer.root_name, Decimal(100))
                self.mine()
        return get_issuer()


def prepare(world, activate_tolls):
    """Mine spendable coins and hand out EVR and two ordinary coins."""
    from Wallet.models import AssetCreationRequest
    world.node.mine(world.operator.address, 20)
    world.mine(100)
    if activate_tolls:
        # Evrmore 2.0 switches tolls on by miners' votes, over windows of 500 blocks.
        world.mine(1600)
        status = world.node.rpc('getblockchaininfo')['bip9_softforks']
        world.has_tolls = any('toll' in name and item['status'] == 'active' for name, item in status.items())
    world.issue(AssetCreationRequest.KIND_MAIN, COIN, quantity='100000', units=2, reissuable=True)
    world.issue(AssetCreationRequest.KIND_MAIN, WHOLE, quantity='1000', units=0, reissuable=False)
    for account in (world.seller, world.buyer):
        for coin, amount in ((COIN, '20000'), (WHOLE, '200')):
            world.send_asset(world.operator, account, coin, Decimal(amount))
            world.mine()
        world.send_evr(world.operator, account, Decimal('5000'))
        world.mine()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--evrmored', default=shutil.which('evrmored'), help='Path to the evrmored binary.')
    parser.add_argument('--only', help=f'Comma-separated scenarios from: {", ".join(SCENARIOS)}')
    parser.add_argument('--mainnet', action='store_true', help='Run as with real coins. Needs the patched node.')
    options = parser.parse_args()
    if not options.evrmored or not os.access(options.evrmored, os.X_OK):
        parser.error('evrmored was not found; pass --evrmored /path/to/evrmored')
    names = options.only.split(',') if options.only else list(SCENARIOS)
    if set(names) - set(SCENARIOS):
        parser.error(f'unknown scenario: {", ".join(set(names) - set(SCENARIOS))}')

    workdir = Path(tempfile.mkdtemp(prefix='tome-chain-'))
    node, ipfs, failures = Node(options.evrmored, workdir, wallet=True), MemoryIPFS(), 0
    try:
        node.start()
        node.check_network()
        version = node.rpc('getnetworkinfo')['subversion']
        print(f'Node {version}')
        configure_django(node, workdir)
        with (
            patch('Media.kubo_api.KuboAPIUploader.upload_bytes', side_effect=ipfs.upload),
            patch('Media.kubo_api.KuboAPIUploader.download_json', side_effect=ipfs.json),
        ):
            world = ChainWorld(node, ipfs)
            prepare(world, activate_tolls='2.0' in version)
            for name in names:
                started = time.monotonic()
                try:
                    note = importlib.import_module(f'chain_scenarios.{name}').run(world)
                    print(f'PASS  {name}  ({time.monotonic() - started:.0f}s)  {note or ""}', flush=True)
                except Exception as exc:
                    failures += 1
                    print(f'FAIL  {name}  {exc}', flush=True)
                    if not isinstance(exc, CheckFailed):
                        traceback.print_exc()
        print(f'\n{len(names) - failures} of {len(names)} scenarios passed')
        return 1 if failures else 0
    finally:
        node.stop()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
