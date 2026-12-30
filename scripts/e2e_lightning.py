#!/usr/bin/env python3
"""End-to-end checks of buying and selling for bitcoin, on private Evrmore and Lightning networks.

    python scripts/e2e_lightning.py --evrmored PATH --lnd PATH --btcd PATH

PATH is the program, or the folder it is in. btcd's folder must also hold btcctl. Everything
runs in a temporary folder and is stopped and removed at the end.

With --mainnet the site runs as it does with real coins. That needs the Evrmore node that
e2e_regtest.py describes. The Bitcoin network stays a private one, and the site takes it for the
real one: no payment here can ever touch real bitcoin.
"""
import argparse
import importlib
import os
import shutil
import sys
import tempfile
import time
import traceback
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_regtest import MODE, ROOT, CheckFailed, Node, World, configure_django  # noqa: E402
from lightning_scenarios.lightning_network import LightningNetwork  # noqa: E402

# seller_payout needs a node without coins of its own, and wallet_bitcoin brings some.
SCENARIOS = ('chain_lock', 'trades', 'attacks', 'seller_payout', 'wallet_bitcoin')


def prepare(world):
    from Wallet.models import AssetCreationRequest as Request
    world.node.mine(world.operator.address, 20)
    world.mine(100)
    if '2.0' in world.node.rpc('getnetworkinfo')['subversion']:
        # Evrmore 2.0 switches tolls on by miners' votes, over windows of 500 blocks.
        world.mine(1600)
    world.issue(Request.KIND_MAIN, 'APPLES', quantity='100000', units=2, reissuable=True)
    world.issue(Request.KIND_MAIN, ROOT, quantity='1000', units=0, reissuable=False)
    world.issue(Request.KIND_SUB, f'{ROOT}/PART', quantity='1000', units=0, reissuable=False)
    for asset in ('APPLES', f'{ROOT}/PART'):
        world.send_asset(world.operator, world.seller, asset, Decimal(500))
        world.mine()
    world.send_evr(world.operator, world.seller, Decimal(5000))
    world.mine()


def take_private_bitcoin_for_real():
    """The private Bitcoin network counts as the main one, and no longer as a test network."""
    from Lightning import bitcoin, lnd, seller
    lnd.REAL_NETWORKS = ('regtest',)
    lnd.TEST_NETWORKS = tuple(name for name in lnd.TEST_NETWORKS if name != 'regtest')
    bitcoin.VERSIONS = bitcoin.TEST_VERSIONS
    seller.REAL_PREFIXES = ('bcrt',)
    seller.TEST_PREFIXES = tuple(prefix for prefix in seller.TEST_PREFIXES if prefix != 'bcrt')


def folder_of(path, program):
    path = Path(path)
    folder = path if path.is_dir() else path.parent
    if not os.access(folder / program, os.X_OK):
        sys.exit(f'{program} was not found in {folder}')
    return folder


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for program in ('evrmored', 'lnd', 'btcd'):
        parser.add_argument(f'--{program}', default=shutil.which(program), help=f'Where {program} is.')
    parser.add_argument('--only', help=f'Comma-separated scenarios from: {", ".join(SCENARIOS)}')
    parser.add_argument('--mainnet', action='store_true', help='Run as with real coins. Needs the patched node.')
    options = parser.parse_args()
    if not (options.evrmored and options.lnd and options.btcd):
        parser.error('pass --evrmored, --lnd and --btcd')
    names = options.only.split(',') if options.only else SCENARIOS
    evrmored = folder_of(options.evrmored, 'evrmored') / 'evrmored'
    lnd, btcd = folder_of(options.lnd, 'lnd'), folder_of(options.btcd, 'btcctl')

    workdir, failures = Path(tempfile.mkdtemp(prefix='tome-lightning-')), 0
    node = Node(str(evrmored), workdir)
    try:
        node.start()
        node.check_network()
        with LightningNetwork(workdir, lnd, btcd) as network:
            configure_django(node, workdir)
            from django.conf import settings
            from Lightning.lnd import setting_name
            if MODE == 'mainnet':
                take_private_bitcoin_for_real()
            setattr(settings, setting_name('URL'), network.seller.url)
            setattr(settings, setting_name('CERT'), str(network.seller.certificate_path))
            setattr(settings, setting_name('MACAROON'), network.seller.macaroon_hex)
            settings.EVRLIGHT_RELAYS = []
            world = World(node)
            world.lightning = network
            prepare(world)
            for name in names:
                started = time.monotonic()
                try:
                    note = importlib.import_module(f'lightning_scenarios.{name}').run(world)
                    print(f'PASS  {name}  ({time.monotonic() - started:.0f}s)  {note or ""}', flush=True)
                except Exception as exc:
                    failures += 1
                    print(f'FAIL  {name}  {exc}', flush=True)
                    if not isinstance(exc, CheckFailed):
                        traceback.print_exc()
        return 1 if failures else 0
    finally:
        node.stop()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
