#!/usr/bin/env python3
"""End-to-end wallet, asset and atomic-swap scenarios on a throwaway regtest node.

The script starts its own evrmored in a temporary data directory, points the
application at it, and drives the application's own transaction builders and
views. Only IPFS is stubbed. Results are checked against the node directly, not
just against the application's database. No existing database, wallet or network
is touched, and everything is removed on exit.

    python scripts/e2e_regtest.py --evrmored /path/to/evrmored
    python scripts/e2e_regtest.py --evrmored /path/to/evrmored --only transfer,expired

Evrmore regtest uses the same address and key prefixes as testnet, so the
application runs in its normal testnet mode. With --mainnet it runs as it does
with real coins. That needs a node built with evrmore-mainnet-style-regtest.patch,
a private chain that uses mainnet's addresses:

    python scripts/e2e_regtest.py --mainnet --evrmored /path/to/patched/evrmored

The test network then has no node at all, so anything that mixes the two fails.
"""

import argparse
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

TOME_DIR = Path(__file__).resolve().parent.parent / 'Tome'
STUB_CID = 'QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG'
MAX_FEE = Decimal('0.5')
ROOT = 'TOMEE2E'
COIN = 'TOMECOIN'
CHANNEL = f'{ROOT}~SWAPS'
REAL_POST = requests.post
# An environment variable, so that the second site of the "other-sites" and "other-markets" scenarios gets it too.
MODE = 'mainnet' if '--mainnet' in sys.argv or os.environ.get('E2E_NETWORK') == 'mainnet' else 'testnet'
os.environ['E2E_NETWORK'] = MODE
BURN_ADDRESS = {'testnet': 'n1BurnXXXXXXXXXXXXXXXXXXXXXXU1qejP', 'mainnet': 'EXBurnXXXXXXXXXXXXXXXXXXXXXXZ8ZjfN'}[MODE]


class CheckFailed(Exception):
    """A scenario's expected outcome was not met."""


def check(condition, message):
    if not condition:
        raise CheckFailed(message)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Node:
    """A private regtest evrmored, queried independently of the application."""

    def __init__(self, binary, datadir, wallet=False):
        self.binary = binary
        self.wallet = wallet
        self.datadir = datadir
        self.port = free_port()
        self.user = 'e2e'
        self.password = secrets.token_hex(16)
        self.url = f'http://127.0.0.1:{self.port}/'
        self.process = None

    def start(self, timeout=120):
        with open(self.datadir / 'node.out', 'ab') as output:
            self.process = subprocess.Popen(
                [
                    self.binary, '-regtest', '-server', '-listen=0', '-dnsseed=0',
                    f'-disablewallet={int(not self.wallet)}', '-txindex', '-addressindex', '-assetindex',
                    '-spentindex', '-timestampindex', f'-datadir={self.datadir}',
                    f'-rpcport={self.port}', f'-rpcuser={self.user}',
                    f'-rpcpassword={self.password}', '-rpcallowip=127.0.0.1',
                ],
                stdout=output, stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f'evrmored exited with {self.process.returncode}: {self.log_tail()}')
            try:
                self.rpc('getblockcount')
                return
            except Exception:
                time.sleep(0.3)
        raise RuntimeError(f'evrmored did not answer within {timeout}s: {self.log_tail()}')

    def check_network(self):
        if not self.rpc('validateaddress', BURN_ADDRESS)['isvalid']:
            raise SystemExit(f'This node does not use the addresses of {MODE}. See the top of e2e_regtest.py.')

    def stop(self):
        if self.process is None or self.process.poll() is not None:
            return
        try:
            self.rpc('stop')
            self.process.wait(timeout=60)
        except Exception:
            self.process.kill()
            self.process.wait(timeout=30)

    def log_tail(self):
        path = self.datadir / 'node.out'
        return path.read_text(errors='replace')[-1500:] if path.exists() else ''

    def rpc(self, method, *params):
        response = REAL_POST(
            self.url,
            json={'jsonrpc': '1.0', 'id': 'e2e', 'method': method, 'params': list(params)},
            auth=(self.user, self.password),
            timeout=60,
        )
        body = json.loads(response.text, parse_float=Decimal)
        if body.get('error'):
            raise RuntimeError(f'{method}: {body["error"]}')
        return body['result']

    def mine(self, address, blocks=1):
        while blocks > 0:
            step = min(blocks, 50)
            self.rpc('generatetoaddress', step, address)
            blocks -= step

    def evr(self, address):
        balance = self.rpc('getaddressbalance', {'addresses': [address]})
        return Decimal(int(balance['balance'])) / Decimal(10 ** 8)

    def asset(self, address, name):
        balances = self.rpc('listassetbalancesbyaddress', address) or {}
        return Decimal(str(balances.get(name, 0)))

    def confirmations(self, txid):
        return int(self.rpc('getrawtransaction', txid, True).get('confirmations') or 0)


class BroadcastFault:
    """Interfere with one chosen sendrawtransaction call made by the application."""

    def __init__(self, skip, action):
        self.skip = skip
        self.action = action
        self.fired = False

    def __call__(self, url, *args, **kwargs):
        payload = kwargs.get('json') or {}
        if payload.get('method') == 'sendrawtransaction' and not self.fired:
            if self.skip:
                self.skip -= 1
            else:
                self.fired = True
                return self.action(url, *args, **kwargs)
        return REAL_POST(url, *args, **kwargs)


@contextmanager
def broadcast_fault(skip, action):
    fault = BroadcastFault(skip, action)
    with patch('Tome.rpc_client.requests.post', fault):
        yield fault


def configure_django(node, workdir):
    os.environ.update({
        'DJANGO_SETTINGS_MODULE': 'Tome.settings',
        # The second site gets the key of the first: copies must tell each other apart even then.
        'DJANGO_SECRET_KEY': os.environ.get('E2E_SECRET_KEY') or secrets.token_hex(32),
        'DJANGO_DEBUG': 'True',
        'DEFAULT_EVRMORE_NETWORK': MODE,
        # The other network has no node, so nothing can go there by mistake.
        **{f'RPC_{name}_{key}': value for name in ('TESTNET', 'MAINNET') for key, value in (
            ('URL', node.url if name == MODE.upper() else 'http://127.0.0.1:1/'),
            ('USER', node.user), ('PASSWORD', node.password),
        )},
        'MAINNET_BROADCAST_ENABLED': str(MODE == 'mainnet'),
        'RPC_TIMEOUT_SECONDS': '60',
        # The scenarios report a price and pay off a loan with it at once. Frontier/tests/test_house_lending.py checks the wait.
        'COUNTING_HOUSE_LIQUIDATION_WAIT_MINUTES': '0',
        # Never a public relay in a test.
        'EVRLIGHT_RELAYS': 'off',
        'IPFS_PUBLIC_GATEWAY_URLS': 'http://127.0.0.1:1/ipfs/',
        'EVRMORE_AUTH_DATABASE_PATH': str(workdir / 'auth.sqlite3'),
        # The scenarios sign staff in without a two-step code, and many people from one address.
        # User/tests_staff_two_step.py and tests_sign_in_limit.py check both.
        'STAFF_TWO_STEP_REQUIRED': 'False',
        'SIGN_IN_FAILURES_PER_ADDRESS': '0',
    })
    sys.path.insert(0, str(TOME_DIR))

    from django.conf import settings
    settings.DATABASES['default']['NAME'] = workdir / 'e2e.sqlite3'
    settings.ALLOWED_HOSTS = ['testserver']

    import django
    django.setup()
    if not os.environ.get('E2E_LOG'):
        logging.disable(logging.CRITICAL)

    from django.core.management import call_command
    from django.db import connection
    # Making the tables takes a while, so other copies of the site start with those of the first.
    empty, database = Path(os.environ.setdefault('E2E_EMPTY_DATABASE', str(workdir / 'empty.sqlite3'))), workdir / 'e2e.sqlite3'
    if empty.exists():
        shutil.copy(empty, database)
    else:
        call_command('migrate', verbosity=0)
        connection.close()
        shutil.copy(database, empty)

    # The site is on one network. Scenarios also call the application between requests, like a job for that network.
    from Settings import middleware
    from Settings.networks import set_site_network
    from Tome.rpc_client import set_active_network_mode
    set_site_network(MODE)
    middleware.clear_active_network_mode = lambda: set_active_network_mode(MODE)
    set_active_network_mode(MODE)


class World:
    """Users, assets and helpers shared by the scenarios."""

    def __init__(self, node):
        self.node = node
        self.metadata = {}
        self.operator = self.make_user('operator', staff=True)
        self.seller = self.make_user('seller')
        self.buyer = self.make_user('buyer')
        self.other = self.make_user('other')
        self.miner = self.make_user('miner')

    def make_user(self, name, staff=False):
        from django.contrib.auth.models import User
        from hdwallet.entropies import BIP39Entropy
        from Wallet.models import UserWallet, WalletAddress
        from Wallet.wallet import Wallet

        user = User.objects.create_user(name, password='e2e-only', is_staff=staff)
        stored = UserWallet.objects.create(
            user=user, name=name, entropy=BIP39Entropy.generate(128), passphrase='',
        )
        keys = Wallet(stored.entropy, stored.passphrase, network_mode=MODE)
        address, wif = keys.get_address(0), keys.get_wif(0)
        WalletAddress.objects.create(
            wallet=stored, network_mode=MODE, address=address, wif=wif,
            account=0, index=0, is_change=False,
        )
        return SimpleNamespace(user=user, address=address, wif=wif)

    def mine(self, blocks=1):
        self.node.mine(self.miner.address, blocks)

    def send_evr(self, sender, receiver, amount):
        from Wallet.rpc import create_and_send_evr_transaction
        return create_and_send_evr_transaction(
            from_address=sender.address, to_address=receiver.address,
            amount_evr=amount, wif_keys=[sender.wif],
        )['txid']

    def send_asset(self, sender, receiver, name, quantity):
        from Wallet.rpc import create_and_send_asset_transfer_transaction
        return create_and_send_asset_transfer_transaction(
            from_address=sender.address, to_address=receiver.address,
            asset_name=name, asset_quantity=quantity, wif_keys=[sender.wif],
        )['txid']

    def issue(self, kind, name, owner=None, **parameters):
        from Wallet.asset_creation import create_asset_for_user
        owner = owner or self.operator
        result = create_asset_for_user(
            owner.user, owner.address, owner.wif,
            kind, name, parameters=parameters, broadcast=True,
        )
        self.mine()
        check(self.node.confirmations(result['txid']) == 1, f'{name} issuance did not confirm')
        return result['txid']

    def seller_unique(self, tag):
        """Mint ROOT#tag and hand it to the seller."""
        from Wallet.models import AssetCreationRequest
        name = f'{ROOT}#{tag}'
        self.metadata.clear()  # of the item before
        self.issue(AssetCreationRequest.KIND_UNIQUE, name, ipfs_hash=STUB_CID)
        self.send_asset(self.operator, self.seller, name, 1)
        self.mine()
        check(self.node.asset(self.seller.address, name) == 1, f'seller did not receive {name}')
        return name

    def offer(self, asset, token='EVR', amount='10', expires_in=timedelta(days=1), owner=None):
        from django.utils import timezone
        from DeFi.models import SwapOffer
        return SwapOffer.objects.create(
            initiator=(owner or self.seller).user, offer_token=asset, offer_amount=Decimal('1'),
            request_token=token, request_amount=Decimal(amount), network_mode=MODE,
            expires_at=timezone.now() + expires_in,
        )

    def client(self, account):
        from django.test import Client
        from User.testing import confirm_password_recently
        client = Client()
        client.force_login(account.user)
        confirm_password_recently(client)
        return client

    def accept(self, offer):
        """Accept as the buyer; return the messages shown to them."""
        from django.contrib.messages import get_messages
        from django.urls import reverse
        response = self.client(self.buyer).post(reverse('accept_swap_offer', args=[offer.pk]))
        check(response.status_code == 302, f'accept returned HTTP {response.status_code}')
        return [str(message) for message in get_messages(response.wsgi_request)]

    def reload(self, offer):
        from DeFi.models import SwapOffer
        return SwapOffer.objects.filter(pk=offer.pk).first()

    def locks(self, offer, status='locked'):
        from DeFi.models import SwapFundingLock
        return SwapFundingLock.objects.filter(swap_offer_id=offer.pk, status=status).count()

    def reconcile(self):
        from django.core.management import call_command
        with open(os.devnull, 'w') as devnull:
            call_command(
                'reconcile_swap_settlements', '--network', MODE,
                '--min-age-minutes', '0', '--rebroadcast', stdout=devnull,
            )

    def unpublished_events(self, offer):
        """Name channel events for this offer that never reached the chain."""
        from API.models import AtomicSwapTransferMessage
        messages = AtomicSwapTransferMessage.objects.filter(swap_offer_id=offer.pk).exclude(status='broadcasted')
        return ''.join(
            f'\n      note: {message.stage} was not published: {message.error_message}' for message in messages
        )

    def snapshot(self, asset, token=None):
        chain = self.node
        return SimpleNamespace(
            seller_asset=chain.asset(self.seller.address, asset),
            buyer_asset=chain.asset(self.buyer.address, asset),
            seller_evr=chain.evr(self.seller.address),
            buyer_evr=chain.evr(self.buyer.address),
            seller_token=chain.asset(self.seller.address, token) if token else None,
            buyer_token=chain.asset(self.buyer.address, token) if token else None,
        )

    def check_evr_swap(self, before, after, price):
        price = Decimal(price)
        check((before.seller_asset, after.seller_asset) == (1, 0), 'the seller still holds the asset')
        check((before.buyer_asset, after.buyer_asset) == (0, 1), 'the buyer does not hold the asset')
        check(after.seller_evr - before.seller_evr == price,
              f'seller received {after.seller_evr - before.seller_evr} EVR, expected {price}')
        fee = before.buyer_evr - after.buyer_evr - price
        check(0 < fee < MAX_FEE, f'buyer paid an unexpected fee of {fee} EVR')
        return fee


def setup_chain(world):
    """Mine spendable coins, then create the root, token and messaging channel."""
    from API.channel_console_lib import DEFAULT_ALLOWED_STAGES
    from API.models import MessageChannelPolicy
    from API.unified_workflow_policy import (
        UNIFIED_WORKFLOW_CHANNEL_KEY,
        UNIFIED_WORKFLOW_POLICY_VERSION,
    )
    from Wallet.models import AssetCreationRequest

    # The app does not skip immature coinbase outputs, so no scenario account
    # mines after its own rewards have matured.
    world.node.mine(world.operator.address, 5)
    world.mine(100)
    world.issue(AssetCreationRequest.KIND_MAIN, ROOT, quantity='1', units=0, reissuable=True)
    world.issue(AssetCreationRequest.KIND_MAIN, COIN, quantity='1000', units=2, reissuable=False)
    world.issue(AssetCreationRequest.KIND_MESSAGING, CHANNEL, ipfs_hash=STUB_CID)
    check(world.node.asset(world.operator.address, CHANNEL) == 1, 'channel asset is not held by the operator')
    # Chain metadata verification reads IPFS, so the verified state is set here.
    MessageChannelPolicy.objects.create(
        channel_key=UNIFIED_WORKFLOW_CHANNEL_KEY, channel_name=CHANNEL, network_mode=MODE,
        version=UNIFIED_WORKFLOW_POLICY_VERSION, status='active',
        owner_account=world.operator.user, manager_account=world.operator.user,
        allowed_stages=list(DEFAULT_ALLOWED_STAGES),
        chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
    )
    for account in (world.seller, world.buyer):
        world.send_evr(world.operator, account, Decimal('500'))
        world.mine()
    world.send_asset(world.operator, world.buyer, COIN, Decimal('100'))
    world.mine()


def scenario_transfer(world):
    """EVR transfer through the wallet's raw transaction builder"""
    before = (world.node.evr(world.buyer.address), world.node.evr(world.other.address))
    txid = world.send_evr(world.buyer, world.other, Decimal('12.5'))
    world.mine()
    check(world.node.confirmations(txid) == 1, 'transfer did not confirm')
    received = world.node.evr(world.other.address) - before[1]
    check(received == Decimal('12.5'), f'recipient got {received} EVR')
    fee = before[0] - world.node.evr(world.buyer.address) - Decimal('12.5')
    check(0 < fee < MAX_FEE, f'unexpected fee {fee}')
    return f'fee {fee} EVR'


def scenario_issue(world):
    """Root and unique assets issued with owner token kept"""
    node, operator = world.node, world.operator
    check(node.asset(operator.address, ROOT) == 1, 'root asset missing')
    check(node.asset(operator.address, f'{ROOT}!') == 1, 'owner token missing')
    name = world.seller_unique('MINTED')
    check(node.asset(operator.address, f'{ROOT}!') == 1, 'owner token was lost while minting a unique asset')
    data = node.rpc('getassetdata', name)
    check(data['ipfs_hash'] == STUB_CID, f'on-chain metadata hash is {data.get("ipfs_hash")}')
    return name


def scenario_explorer(world):
    """The explorer tells a payment, an asset, its holders and an address as the node has them"""
    from django.core.cache import cache
    from django.test import Client
    from django.urls import reverse
    from Explorer import directory

    def page(url_name, /, *args, **query):
        cache.clear()
        response = visitor.get(reverse(url_name, args=args), query)
        check(response.status_code == 200, f'{url_name} {args} returned HTTP {response.status_code}')
        return response

    visitor = Client()
    directory.forget()
    name = world.seller_unique('EXPLORED')
    txid = world.send_evr(world.buyer, world.other, Decimal('3.25'))
    waiting = page('explorer_api_transaction', txid).json()
    check(waiting['confirmations'] == 0, 'a payment in the mempool counts as confirmed')
    check(page('explorer_api_waiting').json()['count'] == 1, 'the waiting payment is not listed')
    world.mine()

    sent = page('explorer_api_transaction', txid).json()
    check((sent['title'], sent['confirmations']) == ('Sent', 1), f'a payment reads {sent["title"]}')
    check(sent['got'] == [{'address': world.other.address, 'amounts': {'EVR': '3.25'}}], f'received: {sent["got"]}')
    paid = Decimal(sent['gave'][0]['amounts']['EVR'])
    check(paid == Decimal('3.25') + Decimal(sent['fee']), f'the sender has {paid} less with a fee of {sent["fee"]}')
    check('Sent' in page('transaction_detail', txid).content.decode(), 'the page does not say what happened')

    asset = page('explorer_api_asset', name=name).json()
    check(asset['holders'] == [{'address': world.seller.address, 'amount': '1'}], f'holders: {asset["holders"]}')
    check(asset['kind'] == 'unique' and asset['txid'], 'the page does not know how the asset was made')
    made = page('explorer_api_transaction', asset['txid']).json()
    check(made['title'] == 'Made a unique asset', f'making an asset reads {made["title"]}')
    page('explorer_asset_detail', name)
    listed = page('explorer_api_assets', q='explored', kind='unique').json()['assets']
    check([entry['name'] for entry in listed] == [name], f'search found {listed}')

    known = page('explorer_api_address', world.buyer.address).json()
    check(Decimal(known['balances']['EVR']) == world.node.evr(world.buyer.address), 'the balance differs from the node')
    check(known['history'][0]['txid'] == txid, 'the newest payment is not on top of the history')
    for name in ('explorer', 'explorer_blocks', 'explorer_waiting', 'explorer_assets', 'explorer_network', 'explorer_tools'):
        page(name)


def listed(world, tag, price='25', token='EVR', **fields):
    """Offer ROOT#tag on the site as the seller. Returns the item and the offer."""
    from django.urls import reverse
    from DeFi.models import SwapOffer
    from Listings.metadata import build_unique_metadata_payload

    asset = world.seller_unique(tag)
    payload, _version = build_unique_metadata_payload(
        root_name=ROOT, asset_tag=tag, name='E2E', description='E2E', image=f'ipfs://{STUB_CID}',
    )
    world.metadata['payload'] = payload
    response = world.client(world.seller).post(reverse('create_listing'), {
        'price': price, 'token_offered': asset, 'preferred_token': token, **fields,
    })
    offer = SwapOffer.objects.filter(offer_token=asset).first()
    if offer is None:
        from django.contrib.messages import get_messages
        raise CheckFailed(f'listing was not created: {[str(m) for m in get_messages(response.wsgi_request)]}')
    return asset, offer


def listed_swap(world, tag):
    """List ROOT#tag on the site, accept it as the buyer, and check both sides."""
    asset, offer = listed(world, tag)
    world.mine()

    check(world.node.asset(world.seller.address, asset) == 0, 'the item is still in the wallet')
    check(world.node.asset(offer.hold.vault.address, asset) == 1, 'the site does not hold the item')
    check(world.node.evr(offer.hold.vault.address) == 1, 'the site does not hold 1 EVR')
    before = world.snapshot(asset)
    before.seller_asset = 1  # waiting at the address of the offer
    shown = world.accept(offer)
    offer = world.reload(offer)
    check(offer.status == 'completed', f'offer is {offer.status}: {shown} {offer.settlement_error}')
    world.mine()
    check(world.node.confirmations(offer.settlement_txid) == 1, 'recorded settlement did not confirm')
    after = world.snapshot(asset)
    after.seller_evr -= 1  # the EVR that was held, all of it
    fee = world.check_evr_swap(before, after, '25')
    check(world.locks(offer) == 0, 'funding locks were left behind')
    check_empty(world, offer.hold)
    return f'fee {fee} EVR{world.unpublished_events(offer)}'


def work():
    """One round of the background worker, for what is held."""
    from django.core.cache import cache
    from DeFi import holds
    from DeFi.models import OfferHold
    # Only what makes it wait between two tries. Sharing remembers other things there.
    cache.delete_many([f'offer-hold-{pk}' for pk in OfferHold.objects.values_list('pk', flat=True)])
    holds.work()


def check_empty(world, hold):
    """Nothing is left at the address of an offer, and the site knows that it is finished."""
    for _round in range(3):
        work()
        world.mine()
    hold.refresh_from_db()
    check(hold.status == 'closed', f'the hold is {hold.status}: {hold.error}')
    left = world.node.rpc('listassetbalancesbyaddress', hold.vault.address)
    check(not left and world.node.evr(hold.vault.address) == 0, 'something was left at the address of the offer')


def scenario_held(world):
    """Offered items wait at an address of the site, and always come back"""
    from django.urls import reverse
    from DeFi import holds
    from DeFi.models import OfferHold, SwapOffer

    node, seller = world.node, world.seller
    had = node.evr(seller.address)

    # Taken down before the item is even in a block, and after.
    for tag, blocks in (('HELD1', 0), ('HELD2', 1)):
        asset, offer = listed(world, tag)
        check(offer.expires_at is None, 'an offer ends by itself')
        if blocks:
            world.mine()
        world.client(seller).post(reverse('cancel_swap_offer', args=[offer.pk]))
        check(not world.unpublished_events(offer), world.unpublished_events(offer))
        world.mine()
        check(node.asset(seller.address, asset) == 1, 'the item did not come back when the offer was taken down')
        check_empty(world, offer.hold)
    paid = had - node.evr(seller.address)
    check(0 < paid < MAX_FEE, f'two offers cost the seller {paid} EVR')

    # Runs out. The page deletes such offers, and the item comes back all the same.
    asset, offer = listed(world, 'HELD3', ends='days', expiry_days='3')
    world.mine()
    from django.utils import timezone
    SwapOffer.objects.filter(pk=offer.pk).update(expires_at=timezone.now())
    shown = world.accept(offer)
    check(any('expired' in message for message in shown), f'an offer that ran out was taken: {shown}')
    world.client(seller).get(reverse('my_swap_offers'))
    check(world.reload(offer) is None, 'the offer is still there')
    check_empty(world, offer.hold)
    check(node.asset(seller.address, asset) == 1, 'the item did not come back when the offer ran out')

    # Paid with another coin, in the same block as the offer.
    asset, offer = listed(world, 'HELD4', token=COIN, price='3.25')
    coins = node.asset(seller.address, COIN)
    shown = world.accept(offer)
    offer = world.reload(offer)
    check(offer.status == 'completed', f'offer is {offer.status}: {shown}')
    world.mine()
    check(node.asset(world.buyer.address, asset) == 1, 'the buyer does not have the item')
    check(node.asset(seller.address, COIN) - coins == Decimal('3.25'), 'the seller got another number of coins')
    check_empty(world, offer.hold)

    # The node is away while the item goes back.
    asset, offer = listed(world, 'HELD5')
    world.mine()
    SwapOffer.objects.filter(pk=offer.pk).update(status='cancelled')
    node.stop()
    work()
    node.start()
    check(OfferHold.objects.get(pk=offer.hold_id).status == 'closing', 'the return was forgotten')
    check_empty(world, offer.hold)
    check(node.asset(seller.address, asset) == 1, 'the item did not come back after the node was away')

    # The reply to the return gets lost.
    asset, offer = listed(world, 'HELD6')
    world.mine()
    SwapOffer.objects.filter(pk=offer.pk).update(status='cancelled')

    def lose_reply(url, *args, **kwargs):
        REAL_POST(url, *args, **kwargs)
        raise requests.exceptions.ReadTimeout('e2e: reply lost')

    with broadcast_fault(0, lose_reply) as fault:
        work()
    check(fault.fired, 'nothing was sent back')
    check_empty(world, offer.hold)
    check(node.asset(seller.address, asset) == 1, 'the item did not come back after a lost reply')

    # Its EVR is gone. The wallet pays for the way back.
    asset, offer = listed(world, 'HELD7')
    world.mine()
    from Wallet.rpc import create_and_send_evr_transaction
    create_and_send_evr_transaction(
        from_address=offer.hold.vault.address, to_address=world.other.address, amount_evr=Decimal('0.99'),
        wif_keys=[offer.hold.vault.wif], fee_evr=Decimal('0.00999'),
    )
    world.mine()
    SwapOffer.objects.filter(pk=offer.pk).update(status='cancelled')
    work()
    world.mine()
    check(node.asset(seller.address, asset) == 1, 'the item did not come back without its EVR')

    # Too little EVR: refused before anything happens.
    poor = world.make_user('poor')
    world.send_evr(world.operator, poor, Decimal('1.05'))
    world.send_asset(world.seller, poor, asset, 1)
    world.mine()
    try:
        holds.check(poor.user, asset, 1)
    except Exception as exc:
        check('You need 1.1 EVR' in str(exc), f'refused because: {exc}')
    else:
        raise CheckFailed('someone without enough EVR could make an offer')
    return f'offering and taking down twice cost {paid} EVR'


def scenario_swap_evr(world):
    """Unique-for-EVR swap, listed and accepted through the site"""
    return listed_swap(world, 'EVRSWAP')


def scenario_lowercase_tag(world):
    """Listing and swapping an item whose tag has lower-case letters"""
    return listed_swap(world, 'gold-Bar.1')


def scenario_same_block(world):
    """Two swaps before the next block, with every event published"""
    from API.models import AtomicSwapTransferMessage

    offers = [world.offer(world.seller_unique(tag)) for tag in ('BLOCK1', 'BLOCK2')]
    world.send_evr(world.operator, world.buyer, Decimal('50'))
    world.mine()
    height = world.node.rpc('getblockcount')
    for offer in offers:
        shown = world.accept(offer)
        stored = world.reload(offer)
        check(stored.status == 'completed', f'offer is {stored.status}: {shown} {stored.settlement_error}')
        check(not world.unpublished_events(offer), world.unpublished_events(offer))
    check(world.node.rpc('getblockcount') == height, 'a block was mined between the swaps')
    world.mine()
    events = AtomicSwapTransferMessage.objects.filter(swap_offer__in=offers)
    for event in events:
        check(world.node.confirmations(event.broadcast_result) == 1, f'{event.stage} did not confirm')
    check(world.node.asset(world.operator.address, CHANNEL) == 1, 'the channel token was lost')
    return f'{len(events)} events in one block'


def scenario_own_fees(world):
    """The site's channel address pays nothing when people list, accept and take down swaps"""
    from django.urls import reverse
    from API.models import AtomicSwapTransferMessage

    # Everything this buyer owns is one coin, so each step has to spend the last one's change.
    buyer, world.buyer = world.buyer, world.make_user('onecoin')
    try:
        world.send_evr(world.operator, world.buyer, Decimal('10.2'))
        world.mine()
        offers = [world.offer(world.seller_unique(tag)) for tag in ('FEES1', 'FEES2')]
        site, seller = world.node.evr(world.operator.address), world.node.evr(world.seller.address)
        shown = world.accept(offers[0])
        stored = world.reload(offers[0])
        check(stored.status == 'completed', f'offer is {stored.status}: {shown} {stored.settlement_error}')
        check(not world.unpublished_events(offers[0]), world.unpublished_events(offers[0]))
        world.mine()
        check(world.node.evr(world.operator.address) == site, 'the site paid a fee for a buyer')
        spent = Decimal('0.2') - world.node.evr(world.buyer.address)
        check(0 < spent < MAX_FEE, f'the buyer paid {spent} EVR in fees')

        # The second one costs all the buyer has left, so the fees are missing. Nothing may happen.
        offers[1].request_amount = world.node.evr(world.buyer.address)
        offers[1].save(update_fields=['request_amount'])
        shown = world.accept(offers[1])
        check(any('for network fees' in message for message in shown), f'the shortage was not explained: {shown}')
        check(world.reload(offers[1]).status == 'pending', 'the offer changed')
        check(not AtomicSwapTransferMessage.objects.filter(swap_offer_id=offers[1].pk).exists(), 'something was recorded')

        world.client(world.seller).post(reverse('cancel_swap_offer', args=[offers[1].pk]))
        check(not world.unpublished_events(offers[1]), world.unpublished_events(offers[1]))
        world.mine()
        check(world.node.evr(world.operator.address) == site, 'the site paid a fee for a seller')
        fee = seller + 10 - world.node.evr(world.seller.address)
        check(0 < fee < MAX_FEE, f'the seller paid {fee} EVR to take the offer down')
        return f'the buyer paid {spent} EVR for the swap and its records, the seller {fee} EVR'
    finally:
        world.buyer = buyer


def dealer_table(world):
    """A funded table of the retired dealer game, as an admin left it when the game ended."""
    from Listings.dec_service import _active_dec_policy
    from Listings.models import DecPokerGameInstance
    from Chain.chain import new_vault
    from Wallet.models import AssetCreationRequest, WalletProfile

    record = new_vault()
    world.issue(AssetCreationRequest.KIND_MAIN, 'E2EPRIZE', quantity='10000', units=2, reissuable=False)
    world.send_asset(world.operator, SimpleNamespace(address=record.address), 'E2EPRIZE', 10000)
    world.mine()
    return DecPokerGameInstance.objects.create(
        creator=world.operator.user, manager_account=record.wallet.user, network_mode=MODE, title='Fees',
        reward_asset_name='E2EPRIZE', reward_asset_units=2, reward_supply=10000, reward_per_win=10,
        entry_fee_evr=Decimal('0.5'), system_fee_address=record.address, channel_policy=_active_dec_policy(MODE),
        vault_profile=WalletProfile.objects.create(
            wallet=record.wallet, address=record, network_mode=MODE, name='DEC Vault E2EPRIZE', is_main=False,
        ),
    )


def scenario_dealer_fees(world):
    """Open hands of the retired dealer game finish at the player's cost, and the rest goes back to the admin"""
    from django.utils import timezone
    from Listings import dec_closing, dec_hands, dec_rules
    from Listings.models import DecPokerGameInstance, DecPokerHand
    from Listings.testing import deal_hand
    from Chain.chain import ChainError

    instance = dealer_table(world)
    player = world.make_user('player')
    world.send_evr(world.operator, player, Decimal('2'))
    world.mine()
    vault = instance.vault_profile.address.address
    site = world.node.evr(world.operator.address)

    def deal():
        # Find a secret number that lets the player win by standing.
        instance.refresh_from_db()
        seed = next(
            f'seed-{number}' for number in range(1000)
            if dec_rules.play_out(f'seed-{number}', 'lucky', instance.next_hand_nonce, 'stand', None)['won']
        )
        DecPokerGameInstance.objects.filter(pk=instance.pk).update(
            active_server_seed_secret=seed, active_server_seed_hash=dec_rules.sha256_hex(seed),
        )
        instance.refresh_from_db()
        return deal_hand(player.user, instance, Decimal('0.5'))

    def vault_evr():
        return world.node.evr(vault) + (0 if instance.system_fee_address == vault else
                                        world.node.evr(instance.system_fee_address))

    before = vault_evr()
    hand = dec_hands.choose_dec_poker_hand(deal(), 'stand')
    check(hand.settlement_status == 'settled', f'hand is {hand.settlement_status}: {hand.settlement_error}')
    check((hand.spend_message_status, hand.reward_message_status) == ('broadcasted', 'broadcasted'),
          f'records were not published: {hand.outcome_detail["message_events"]}')
    world.mine()
    check(world.node.confirmations(hand.reward_txid) == 1, 'the prize did not confirm')
    check(world.node.asset(player.address, 'E2EPRIZE') == hand.reward_amount, 'the prize did not arrive')
    check(world.node.evr(world.operator.address) == site, 'the site paid to record a hand')
    check(vault_evr() == before + Decimal('0.5'), f'the vault paid for the prize ')
    fees = Decimal('1.5') - world.node.evr(player.address)
    check(0 < fees < MAX_FEE, f'the player paid {fees} EVR in fees')

    # The player empties their wallet after betting. The prize waits, then arrives.
    hand = deal()
    world.mine()
    world.send_evr(player, world.other, world.node.evr(player.address) - Decimal('0.008'))
    world.mine()
    hand = dec_hands.choose_dec_poker_hand(hand, 'stand')
    check(hand.settlement_status == 'settling' and hand.settlement_error == dec_hands.PRIZE_NEEDS_EVR,
          f'hand is {hand.settlement_status}: {hand.settlement_error}')
    world.send_evr(world.operator, player, Decimal('1'))
    world.mine()
    DecPokerHand.objects.update(last_step_at=timezone.now() - timedelta(minutes=5))
    counts = dec_hands.finish_waiting_hands()
    check(counts['paid'] == 1, f'the waiting prize was not sent: {counts}')
    world.mine()

    # Prizes that were sent a moment ago are kept back until they are certain.
    left = dec_closing.leftovers(instance)
    check(left['owed'] == 20, f'{left["owed"]} is kept for prizes')
    DecPokerHand.objects.update(settled_at=timezone.now() - timedelta(hours=1))
    had, held = world.node.asset(world.operator.address, 'E2EPRIZE'), world.node.asset(vault, 'E2EPRIZE')
    payer = world.make_user('closer')
    world.send_evr(world.operator, payer, Decimal('1'))
    world.mine()
    evr, before = world.node.evr(vault), world.node.evr(world.operator.address)
    action = dec_closing.send_back(payer.user, instance)
    world.mine()
    check(world.node.confirmations(action.txid) == 1, 'what was left did not go back')
    check((world.node.asset(vault, 'E2EPRIZE'), world.node.evr(vault)) == (0, 0), 'something is still in the vault')
    check(world.node.asset(world.operator.address, 'E2EPRIZE') == had + held, 'the admin did not get the coins back')
    check(world.node.evr(world.operator.address) == before + evr, 'the admin did not get the EVR of the table')
    check(world.node.evr(payer.address) == 1 - action.fee_evr, 'the network fee was not paid by who asked')
    try:
        dec_closing.send_back(payer.user, instance)
        raise CheckFailed('an empty vault was sent back again')
    except ChainError:
        pass
    return f'the player paid {fees} EVR in fees for a won hand, sending the rest back cost {action.fee_evr} EVR'


def scenario_announce(world):
    """Two announcements in one block, recognized by the node as owner messages"""
    import uuid
    from django.core.cache import cache
    from django.urls import reverse
    from Announcements.models import Announcement
    from Wallet.models import TrackedAsset, TrackedAssetHolding

    node, operator, token = world.node, world.operator, f'{ROOT}!'
    tracked, _created = TrackedAsset.objects.get_or_create(symbol=token, network_mode=MODE)
    TrackedAssetHolding.objects.update_or_create(asset=tracked, user=operator.user, defaults={'quantity': 1})
    evr_before = node.evr(operator.address)
    client = world.client(operator)
    for title in ('First', 'Second'):
        client.post(reverse('announcement_create'), {
            'post_id': str(uuid.uuid4()), 'asset': ROOT, 'title': title, 'message': 'E2E', 'understood': 'on',
        })
    posted = list(Announcement.objects.order_by('id'))
    check([item.status for item in posted] == ['sent', 'sent'], f'{[(i.status, i.error) for i in posted]}')
    world.mine()
    log = (node.datadir / 'regtest' / 'debug.log').read_text(errors='replace')
    for item in posted:
        check(node.confirmations(item.txid) == 1, f'{item.title} did not confirm')
        # The node shortens transaction ids in its log.
        recognized = [line for line in log.splitlines() if 'Got message' in line and item.txid[:10] in line]
        check(recognized and token in recognized[0], 'the node did not recognize the owner message')
    check(node.asset(operator.address, token) == 1, 'the owner token was lost')

    cache.clear()
    page = world.client(world.buyer).get(reverse('explorer_asset_detail', args=[ROOT])).content.decode()
    check('First' in page and 'Second' in page, 'the asset page does not show the announcements')
    check(
        set(Announcement.objects.values_list('status', flat=True)) == {'confirmed'},
        'the announcements were not marked as confirmed',
    )
    return f'fees {evr_before - node.evr(operator.address)} EVR for two'


def scenario_replace_wallet(world):
    """Replacing a wallet and moving everything out of the old one"""
    from django.contrib.messages import get_messages
    from django.urls import reverse
    from Wallet.models import AssetCreationRequest, UserWallet, WalletAddress, WalletProfile
    from Wallet.wallet import Wallet

    node, account, url = world.node, world.make_user('mover'), reverse('replace_wallet')
    stored = UserWallet.objects.get(user=account.user)
    second = Wallet(stored.entropy, '', network_mode=MODE)
    second_address = second.get_address(1)
    WalletAddress.objects.create(
        wallet=stored, network_mode=MODE, address=second_address, wif=second.get_wif(1),
        account=0, index=1, is_change=False,
    )
    item = f'{ROOT}#moved'
    world.issue(AssetCreationRequest.KIND_UNIQUE, item, ipfs_hash=STUB_CID)
    world.send_asset(world.operator, account, item, 1)
    world.mine()
    world.send_asset(world.operator, SimpleNamespace(address=second_address), COIN, Decimal('7.25'))
    world.mine()
    world.send_evr(world.operator, account, Decimal('20'))
    world.mine()

    client = world.client(account)
    client.post(url, {'action': 'replace', 'confirm_password': 'e2e-only'})
    response = client.post(url, {'action': 'move', 'confirm_password': 'e2e-only'})
    shown = [str(message) for message in get_messages(response.wsgi_request)]
    world.mine()

    new = WalletProfile.objects.get(wallet__user=account.user, is_main=True).address.address
    check(new not in (account.address, second_address), 'the wallet kept its old address')
    for old in (account.address, second_address):
        check(node.evr(old) == 0 and not node.rpc('listassetbalancesbyaddress', old), f'{old} is not empty: {shown}')
    check(node.asset(new, item) == 1, f'the item did not arrive: {shown}')
    check(node.asset(new, COIN) == Decimal('7.25'), f'the coins did not arrive: {shown}')
    fee = Decimal('20') - node.evr(new)
    check(0 < fee < MAX_FEE, f'unexpected fee {fee}')
    return f'fee {fee} EVR'


def scenario_swap_asset(world):
    """Unique-for-fungible swap with token change"""
    asset = world.seller_unique('COINSWAP')
    offer = world.offer(asset, token=COIN, amount='12.34')
    before = world.snapshot(asset, COIN)
    shown = world.accept(offer)
    offer = world.reload(offer)
    check(offer.status == 'completed', f'offer is {offer.status}: {shown} {offer.settlement_error}')
    world.mine()
    after = world.snapshot(asset, COIN)
    check((after.seller_asset, after.buyer_asset) == (0, 1), 'unique asset did not change hands')
    check(after.seller_token - before.seller_token == Decimal('12.34'), 'seller token credit is wrong')
    check(before.buyer_token - after.buyer_token == Decimal('12.34'), 'buyer token debit is wrong')
    check(world.node.confirmations(offer.settlement_txid) == 1, 'recorded settlement did not confirm')


def scenario_double_spend(world):
    """Double spends refused, by the node and by the swap flow"""
    from Wallet.rpc import create_raw_asset_transfer_transaction, sign_and_broadcast_raw_transaction

    asset = world.seller_unique('DOUBLE')
    conflicting = [
        create_raw_asset_transfer_transaction(
            from_address=world.seller.address, to_address=receiver.address,
            asset_name=asset, asset_quantity=1,
        )['raw_tx']
        for receiver in (world.other, world.buyer)
    ]
    offer = world.offer(asset)
    buyer_evr = world.node.evr(world.buyer.address)
    first = sign_and_broadcast_raw_transaction(conflicting[0], wif_keys=[world.seller.wif])
    try:
        sign_and_broadcast_raw_transaction(conflicting[1], wif_keys=[world.seller.wif])
    except Exception as exc:
        rejection = str(exc)
    else:
        raise CheckFailed('a second spend of the same input was accepted')

    world.accept(offer)
    offer = world.reload(offer)
    check(offer.status == 'pending', f'offer is {offer.status} after its asset was spent elsewhere')
    check(world.locks(offer) == 0, 'funding locks were left behind')
    world.mine()
    check(world.node.confirmations(first) == 1, 'the first spend did not confirm')
    check(world.node.asset(world.other.address, asset) == 1, 'the asset is not with the first recipient')
    # The buyer pays to record their own attempt, and nothing else.
    lost = buyer_evr - world.node.evr(world.buyer.address)
    check(0 <= lost < MAX_FEE, f'the buyer lost {lost} EVR on a refused swap')
    return rejection.splitlines()[0][:80]


def recovered_swap(world, offer, asset, before, price):
    """After an interrupted broadcast, reconcile and check that the swap settled exactly once."""
    offer = world.reload(offer)
    check(offer is not None, 'the interrupted offer was deleted')
    check(offer.status in {'settling', 'completed'}, f'offer is {offer.status} after an uncertain broadcast')
    if offer.status == 'settling':
        check(world.locks(offer) == 2, 'funds were unlocked while the outcome was unknown')
        world.reconcile()
        offer = world.reload(offer)
    world.mine()
    check(offer.status == 'completed', f'offer is {offer.status} after reconciliation: {offer.settlement_error}')
    world.check_evr_swap(before, world.snapshot(asset), price)
    check(world.node.confirmations(offer.settlement_txid) >= 1, 'recorded settlement did not confirm')
    check(world.locks(offer) == 0, 'funding locks were left behind')
    return 'reconciled to completed'


def scenario_node_stopped(world):
    """Node stops just before the settlement broadcast"""
    asset = world.seller_unique('STOPPED')
    offer = world.offer(asset, amount='7')
    before = world.snapshot(asset)

    def stop_node(url, *args, **kwargs):
        world.node.stop()
        return REAL_POST(url, *args, **kwargs)

    # The first broadcast is the settlement_lock_created channel message.
    with broadcast_fault(1, stop_node) as fault:
        world.accept(offer)
    check(fault.fired, 'the settlement broadcast was never attempted')
    check(world.reload(offer).status != 'completed', 'offer completed although nothing was broadcast')
    world.node.start()
    unchanged = world.snapshot(asset)
    check(unchanged.seller_asset == 1 and unchanged.buyer_asset == 0, 'asset moved without a broadcast')
    return recovered_swap(world, offer, asset, before, '7')


def scenario_reply_lost(world):
    """Settlement reaches the node but its reply is lost"""
    asset = world.seller_unique('REPLYLOST')
    offer = world.offer(asset, amount='6')
    before = world.snapshot(asset)

    def lose_reply(url, *args, **kwargs):
        REAL_POST(url, *args, **kwargs)
        raise requests.exceptions.ReadTimeout('e2e: reply lost')

    with broadcast_fault(1, lose_reply) as fault:
        world.accept(offer)
    check(fault.fired, 'the settlement broadcast was never attempted')
    result = recovered_swap(world, offer, asset, before, '6')
    world.mine()
    world.check_evr_swap(before, world.snapshot(asset), '6')
    return result


def scenario_restart(world):
    """Node restart keeps an unconfirmed transfer and the app reconnects"""
    before = world.node.evr(world.other.address)
    txid = world.send_evr(world.seller, world.other, Decimal('3'))
    world.node.stop()
    world.node.start()
    deadline = time.monotonic() + 30
    while txid not in world.node.rpc('getrawmempool'):
        check(time.monotonic() < deadline, 'unconfirmed transfer was lost in the restart')
        time.sleep(0.3)
    world.mine()
    second = world.send_evr(world.seller, world.other, Decimal('2'))
    world.mine()
    check(world.node.confirmations(txid) == 2 and world.node.confirmations(second) == 1, 'transfers did not confirm')
    check(world.node.evr(world.other.address) - before == 5, 'recipient balance is wrong')


def scenario_expired(world):
    """Expired offer cannot be accepted"""
    asset = world.seller_unique('EXPIRED')
    offer = world.offer(asset, expires_in=timedelta(seconds=-1))
    before = world.snapshot(asset)
    world.accept(offer)
    stored = world.reload(offer)
    check(stored is None or stored.status == 'expired', f'offer is {stored and stored.status}')
    check(world.locks(offer) == 0, 'funding locks were created')
    world.mine()
    after = world.snapshot(asset)
    fee = before.seller_evr - after.seller_evr
    check(0 < fee < MAX_FEE, f'the seller paid {fee} EVR to record that the offer ended')
    after.seller_evr = before.seller_evr
    check(after == before, 'balances changed for an expired offer')


def tag_address(world, account, label):
    """Put a label on the account's own address. After get_tx_tag_address_hex in Evrmore's
    test/functional/feature_raw_restricted_assets.py (MIT License, The Evrmore Core Developers)."""
    from Wallet.rpc import (
        _resolve_burn_address,
        broadcast_signed_transaction,
        create_raw_asset_operation_transaction,
        sign_raw_transaction,
    )
    raw = create_raw_asset_operation_transaction(
        from_address=account.address, operation_address=account.address,
        operation_payload={'tag_addresses': {
            'qualifier': label, 'addresses': [account.address],
            'change_quantity': int(world.node.asset(account.address, label)),
        }},
        burn_amount_evr=Decimal('0.1'), burn_address=_resolve_burn_address('add_null_qualifier_tag'),
        authorization_asset_name=label, authorization_change_output_required=False,
    )
    broadcast_signed_transaction(sign_raw_transaction(raw['raw_tx'], wif_keys=[account.wif]))
    world.mine()


def scenario_new_account(world):
    """A new account without staff rights makes a wallet and its first coin, only through the site"""
    from django.contrib.auth.models import User
    from django.contrib.messages import get_messages
    from django.test import Client
    from django.urls import reverse
    from Wallet.models import WalletAddress

    user = User.objects.create_user('newcomer', password='e2e-only')
    client = Client()
    client.force_login(user)
    page = reverse('asset_creation_wizard')

    def create(mode):
        """Press a button on the form, then answer the password question as a browser would."""
        form = {
            'asset_kind': 'main', 'asset_name': 'NEWCOMER', 'quantity': '5', 'units': '0',
            'details_mode': 'none', 'execution_mode': mode,
        }
        response = client.post(page, form)
        if b'name="confirm_password"' in response.content:
            response = client.post(page, {**form, 'confirm_password': 'e2e-only'})
        return ' '.join(str(message) for message in get_messages(response.wsgi_request))

    without_wallet = create('broadcast')
    check('no wallet yet' in without_wallet, f'without a wallet: {without_wallet}')
    client.post(reverse('portfolio'), {'action': 'create_wallet', 'wallet_name': 'First'})
    client.get(reverse('portfolio'))
    address = WalletAddress.objects.get(
        wallet__user=user, network_mode=MODE, account=0, index=0, is_change=False,
    ).address
    without_coins = create('broadcast')
    check('EVR' in without_coins and not world.node.rpc('getrawmempool'), f'without coins: {without_coins}')
    world.send_evr(world.operator, SimpleNamespace(address=address), Decimal('501'))
    world.mine()
    checked = create('preflight')
    check('would accept' in checked, f'the check failed: {checked}')
    said = create('broadcast')
    world.mine()
    check(world.node.asset(address, 'NEWCOMER') == 5, f'the coin was not made: {said}')
    left = world.node.evr(address)
    check(Decimal('0.5') < left < 1, f'{left} EVR came back')
    return without_coins


def scenario_create(world):
    """An ordinary user creates every kind of asset and gets all the change back

    The checks of the recorded fields and of bad IPFS hashes follow Evrmore's own
    test/functional/feature_rawassettransactions.py and feature_raw_restricted_assets.py
    (MIT License, The Evrmore Core Developers).
    """
    from django.contrib.messages import get_messages
    from django.urls import reverse
    from Wallet.asset_creation import ASSET_KINDS
    from Wallet.rpc import _resolve_burn_address

    node, maker, stranger = world.node, world.make_user('maker'), world.make_user('stranger')
    for account in (maker, stranger):
        world.send_evr(world.operator, account, Decimal('4000'))
        world.mine()

    def submit(account, kind, name, mode='broadcast', **fields):
        response = world.client(account).post(reverse('asset_creation_wizard'), {
            'asset_kind': kind, 'asset_name': name, 'quantity': '5', 'units': '0', 'details_mode': 'file',
            'ipfs_hash': cid, 'verifier_string': '#MAKERS', 'execution_mode': mode, **fields,
        })
        return ' '.join(str(message) for message in get_messages(response.wsgi_request))

    def pending():
        return node.rpc('getrawmempool')

    cid = 'QmcvyefkqQX3PpjpY5L8B2yMd47XrVwAipr6cxUt2zvYU8'
    bad_cid = f'R{cid[1:]}'
    world.metadata['payload'] = {}
    fees = []
    # Each name needs a control token or label that an earlier one brought.
    for kind, name, control in (
        ('main', 'MAKER', None),
        ('sub', 'MAKER/SMALL', 'MAKER!'),
        ('unique', 'MAKER#one', 'MAKER!'),
        ('messaging_channel', 'MAKER~NEWS', 'MAKER!'),
        ('qualifier', '#MAKERS', None),
        ('sub_qualifier', '#MAKERS/#GOLD', '#MAKERS'),
        ('restricted', '$MAKER', 'MAKER!'),
    ):
        evr = node.evr(maker.address)
        held = node.asset(maker.address, control) if control else None
        if kind == 'restricted':
            refused = submit(maker, kind, name)
            check('did not accept the rule' in refused, f'an address without the label was accepted: {refused}')
            tag_address(world, maker, '#MAKERS')
            evr = node.evr(maker.address)
        refused = submit(maker, kind, name, ipfs_hash=bad_cid)
        check('not created' in refused and not pending(), f'{name} was accepted with a bad file address: {refused}')
        checked = submit(maker, kind, name, mode='preflight')
        check('would accept' in checked and not pending(), f'checking {name}: {checked}')
        said = submit(maker, kind, name)
        check(len(pending()) == 1, f'{name} was not sent: {said}')
        again = submit(maker, kind, name)
        check(len(pending()) == 1, f'{name} was paid for twice: {again}')

        transaction = node.rpc('getrawtransaction', pending()[0], True)
        burn_address = _resolve_burn_address(ASSET_KINDS[kind].burn_key)
        paid_to = {address for output in transaction['vout'] for address in output['scriptPubKey'].get('addresses', [])}
        check(paid_to <= {maker.address, burn_address}, f'{name} paid someone else: {paid_to}')
        world.mine()
        fee = evr - node.evr(maker.address) - ASSET_KINDS[kind].cost
        check(0 < fee < MAX_FEE, f'{name} cost {fee} EVR more than the price')
        fees.append(fee)
        check(node.asset(maker.address, name) > 0, f'the maker does not hold {name}')
        single = kind in ('unique', 'messaging_channel')
        data = node.rpc('getassetdata', name)
        check(
            (data['amount'], data['units'], data['has_ipfs'], data['ipfs_hash']) == (1 if single else 5, 0, 1, cid),
            f'the blockchain records {name} as {data}',
        )
        if control:
            check(node.asset(maker.address, control) == held, f'{control} did not come back after making {name}')
    check(node.asset(maker.address, 'MAKER!') == 1, 'the maker lost the control token')

    # The form offers what the maker controls, and an item can go under a sub asset too.
    def offered_to(account):
        page = world.client(account).get(reverse('asset_creation_wizard')).content.decode()
        return set(re.findall(r'name="parent_asset" value="([^"]+)"', page))

    offered = offered_to(maker)
    check(offered == {'MAKER', 'MAKER/SMALL', '#MAKERS'}, f'the maker was offered {offered}')
    check(not offered_to(stranger), 'the stranger was offered something to create under')
    for kind, parent, typed, name in (
        ('sub', 'MAKER', 'big', 'MAKER/BIG'),
        ('unique', 'MAKER/SMALL', 'one', 'MAKER/SMALL#one'),
        ('messaging_channel', 'MAKER/SMALL', 'news', 'MAKER/SMALL~NEWS'),
    ):
        answer = world.client(maker).get(reverse('check_asset_name'), {
            'asset_kind': kind, 'parent_asset': parent, 'asset_name': typed,
        }).json()
        check((answer['name'], answer['state']) == (name, 'free'), f'checking {name}: {answer}')
        said = submit(maker, kind, typed, parent_asset=parent)
        world.mine()
        check(node.asset(maker.address, name) > 0, f'{name} was not made: {said}')
        check(node.asset(maker.address, f'{parent}!') == 1, f'{parent}! did not come back')

    evr = node.evr(stranger.address)
    for kind, name in (('main', 'MAKER'), ('sub', 'MAKER/FAKE'), ('unique', 'MAKER#fake')):
        said = submit(stranger, kind, name)
        check(not pending() and 'not created' in said, f'a stranger could make {name}: {said}')
    check(node.evr(stranger.address) == evr, 'a refused request cost the stranger EVR')
    return f'highest network fee {max(fees)} EVR'


class SecondSite:
    """Another copy of the site: its own process, database, users and key, on the same network."""

    def __init__(self, node, relay, workdir):
        workdir.mkdir()
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name('second_site.py')), str(workdir)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            env={
                **os.environ, 'E2E_NODE': json.dumps([node.url, node.user, node.password]), 'E2E_RELAY': relay.url,
                'E2E_SECRET_KEY': os.environ['DJANGO_SECRET_KEY'],
            },
        )
        self.address = self.ask('address')

    def ask(self, *command):
        self.process.stdin.write(json.dumps(command) + '\n')
        self.process.stdin.flush()
        answer = self.process.stdout.readline()
        check(answer, 'the second site stopped')
        return json.loads(answer)

    def stop(self):
        self.process.stdin.close()
        self.process.wait(timeout=20)


def scenario_other_sites(world):
    """Swaps seen on, and taken from, another copy of the site"""
    from django.conf import settings
    from django.core.cache import cache
    from DeFi import shared_swaps
    from DeFi.models import SwapOffer
    from Wallet.rpc import create_raw_atomic_asset_evr_swap_transaction

    from lightning_scenarios.relay import Relay

    node, relay = world.node, Relay()
    SwapOffer.objects.all().delete()
    settings.EVRLIGHT_RELAYS = [relay.url]
    other = None
    try:
        other = SecondSite(node, relay, node.datadir / 'second-site')
        world.send_evr(world.operator, SimpleNamespace(address=other.address), Decimal('100'))
        world.mine()
        world.send_asset(world.operator, SimpleNamespace(address=other.address), COIN, Decimal('30'))
        world.mine()

        def work():
            cache.delete('shared-swaps-read')
            shared_swaps.exchange()

        # The first two are held by the site, and the third is from before it did that.
        first, for_evr = listed(world, 'SHARED1', price='12.5')
        second, for_coin = listed(world, 'shared2', price='7.25', token=COIN)
        third = world.seller_unique('SHARED3')
        private = world.offer(third)
        SwapOffer.objects.filter(pk=private.pk).update(counterparty=world.other.user)
        # A swap whose item the seller no longer has must not appear anywhere.
        gone = world.offer(f'{ROOT}#NOTHERE')
        work()
        seen = other.ask('look')
        check(sorted(seen) == sorted([[first, '12.5', 'EVR'], [second, '7.25', COIN]]), f'the other site shows {seen}')

        # Neither site has a public address, and each sees the games of the other.
        from Casino import shared_games
        from Quibloom.models import Garden
        from Quibloom.test_game import open_garden
        garden = open_garden(coin=COIN)
        Garden.objects.filter(pk=garden.pk).update(title='Garden here', network_mode=MODE)
        other.ask('open_garden', 'Garden there', COIN)
        work()
        check(other.ask('games') == ['Garden here'], 'the other site does not show the game of this one')
        work()
        check([one.title for one in shared_games.open_elsewhere()] == ['Garden there'], 'the game of the other site is missing')
        garden.delete()
        work()
        check(other.ask('games') == [], 'a game that is over is still shown')

        # Someone changes the price, or claims an item that isn't theirs, and republishes it.
        event = next(event for event in relay.events if first in event['content'])
        from Lightning import nostr
        stranger = nostr.new_key()
        for changes in ({'price': '0.001'}, {}, {'address': world.other.address}):
            relay.events.append(nostr.make_event(
                stranger, event['kind'], json.dumps({**json.loads(event['content']), **changes}), event['tags'],
            ))
        check(len(other.ask('look')) == 2, 'a false offer was believed')

        before, evr = world.snapshot(first), node.evr(other.address)
        check(other.ask('take', first) == 'asked', 'the swap was not asked for')
        work()
        world.mine()
        check(other.ask('state', first) == ['completed', ''], f'the buyer sees {other.ask("state", first)}')
        for_evr.refresh_from_db()
        check(for_evr.status == 'completed' and node.confirmations(for_evr.settlement_txid) == 1, 'the swap did not settle')
        # The payment came by the address of the offer, and one more fee was paid out of the EVR held there.
        got = world.node.evr(world.seller.address) - before.seller_evr - Decimal('12.5')
        check(1 - MAX_FEE < got < 1, f'the seller got {got} EVR back besides the price')
        check_empty(world, for_evr.hold)
        check(node.asset(other.address, first) == 1, 'the item did not arrive')
        fee = evr - node.evr(other.address) - Decimal('12.5')
        check(0 < fee < MAX_FEE, f'the buyer paid a fee of {fee}')

        had = node.asset(world.seller.address, COIN)
        other.ask('take', second)
        work()
        world.mine()
        check(other.ask('state', second)[0] == 'completed', f'the buyer sees {other.ask("state", second)}')
        check(node.asset(other.address, second) == 1, 'the second item did not arrive')
        check(node.asset(world.seller.address, COIN) - had == Decimal('7.25'), 'the seller got another number of coins')
        check_empty(world, for_coin.hold)
        work()
        check(other.ask('look') == [], 'swaps that are done are still shown')

        # Whoever made an item can sell it from the transaction that made it.
        fresh = f'{ROOT}#SHAREDNEW'
        world.metadata.clear()  # of the items before
        world.issue('unique', fresh, ipfs_hash=STUB_CID)
        world.offer(fresh, amount='3', owner=world.operator)
        lies = node.rpc('getaddressutxos', {'addresses': [world.operator.address], 'assetName': fresh})[0]
        lies = node.rpc('gettxout', lies['txid'], lies['outputIndex'])['scriptPubKey']['type']
        check(lies == 'new_asset', f'the new item already moved: {lies}')
        work()
        other.ask('look')
        had = node.evr(world.operator.address)
        other.ask('take', fresh)
        work()
        world.mine()
        check(other.ask('state', fresh)[0] == 'completed', f'the buyer sees {other.ask("state", fresh)}')
        check(node.asset(other.address, fresh) == 1, 'the new item did not arrive')
        check(node.evr(world.operator.address) - had == 3, 'the maker of the new item got another amount')
        work()

        # What a dishonest site could send to the seller's side.
        offer = world.offer(third, amount='10')
        built = create_raw_atomic_asset_evr_swap_transaction(
            seller_address=world.seller.address, buyer_address=world.buyer.address, asset_name=third,
            asset_quantity=1, payment_evr=Decimal('9.99'),
        )
        cheap = node.rpc('signrawtransaction', built['raw_tx'], None, [world.buyer.wif])['hex']
        own = node.rpc('getaddressutxos', {'addresses': [world.seller.address]})
        coin = max(own, key=lambda item: int(item['satoshis']))
        full = create_raw_atomic_asset_evr_swap_transaction(
            seller_address=world.seller.address, buyer_address=world.buyer.address, asset_name=third,
            asset_quantity=1, payment_evr=Decimal('10'),
        )
        greedy = node.rpc('createrawtransaction', [
            *({'txid': item['txid'], 'vout': item['vout']} for item in full['inputs']),
            {'txid': coin['txid'], 'vout': coin['outputIndex']},
        ], {**{key: value for output in full['outputs'] for key, value in output.items()}})
        for wrong, reason in ((cheap, 'price'), (greedy, 'exactly the item'), (full['raw_tx'], 'signed'), ('zz', 'read')):
            try:
                shared_swaps.settle(str(offer.reconciliation_id), wrong)
            except shared_swaps.SharedSwapError as exc:
                check(reason in str(exc), f'refused because: {exc}')
            else:
                raise CheckFailed(f'a swap that should fail on {reason!r} was signed')
        check(world.reload(offer).status == 'pending', 'a refused swap changed the offer')
        check(node.asset(world.seller.address, third) == 1, 'the item is gone')

        # Taken down here means gone there, and a late order is refused.
        work()
        check([row[0] for row in other.ask('look')] == [third], 'the new offer is not shown')
        other.ask('take', third)
        SwapOffer.objects.filter(pk=offer.pk).update(status='cancelled')
        work()
        check(other.ask('state', third)[0] == 'failed', 'an ended offer could still be taken')
        check(other.ask('look') == [] and node.asset(world.seller.address, third) == 1, 'an ended offer is still shown')
        text = json.dumps(relay.events)
        check('"tx"' not in text and world.seller.wif not in text, 'the relay saw something private')
        check(gone.pk and world.reload(gone).shared_at is None, 'an offer without its item was shared')
    finally:
        settings.EVRLIGHT_RELAYS = []
        SwapOffer.objects.all().delete()
        if other:
            other.stop()
        relay.shutdown()
        relay.server_close()
    return f'the buyer on the other site paid {fee} EVR in fees'


def scenario_other_markets(world):
    """Orders of a market filled from two other copies of the site"""
    from django.conf import settings
    from django.contrib.messages import get_messages
    from django.core.cache import cache
    from django.urls import reverse
    from django.utils import timezone
    from DeFi import shared_swaps
    from Lightning import nostr
    from Listings import shared_markets
    from Listings.models import BalanceLock, LimitOrder, MarketFillSettlement, OrderExecution, TradingPair
    from Listings.views import _create_reserved_limit_order
    from Wallet import rpc as wallet_rpc

    from lightning_scenarios.relay import Relay

    node, relay, gold = world.node, Relay(), 'TOMEGOLD'
    seller, buyer, cheat = world.seller, world.buyer, world.other
    settings.EVRLIGHT_RELAYS = [relay.url]
    sites, fees = [], []

    def work():
        cache.delete('shared-swaps-read')
        shared_swaps.exchange()

    def held(address):
        return {'EVR': node.evr(address), gold: node.asset(address, gold), COIN: node.asset(address, COIN)}

    def change(address, before):
        return {coin: amount - before[coin] for coin, amount in held(address).items()}

    def place(account, pair, side, price, quantity):
        """Place an order on the page. The owner pays only for recording it, which is over before anything is measured."""
        response = world.client(account).post('/listings/dex/limit-order/', {
            'pair_id': pair.pk, 'side': side, 'price': price, 'quantity': quantity,
        })
        order = LimitOrder.objects.filter(user=account.user, trading_pair=pair, side=side).order_by('-pk').first()
        shown = [str(message) for message in get_messages(response.wsgi_request)]
        check(order and order.price == Decimal(price) and order.status == 'pending', f'no order was placed: {shown}')
        world.mine()
        work()
        order.refresh_from_db()
        return order

    def forget():
        """Make this site tell the others about its markets again, as it does every few minutes."""
        for pair in TradingPair.objects.all():
            cache.delete(f'shared-market-told-{pair.pk}')

    def is_asked(messages):
        return messages == ['Your half of the trade is signed and on its way to the other site.']

    def fill(site, order, quantity):
        """Fill an order from another site and check every coin on both sides."""
        pair, owner = order.trading_pair, seller if order.user == seller.user else buyer
        total = order.price * Decimal(quantity)
        site.ask('look_markets')
        owner_had, taker_had = held(owner.address), held(site.address)
        said = site.ask('take_order', pair.base_token, pair.quote_token, order.side, quantity)
        check(is_asked(said), f'the trade was not asked for: {said}')
        work()
        world.mine()
        state = site.ask('market_state')
        check((state['status'], state['error']) == ('completed', ''), f'whoever filled it sees {state}')
        check(node.confirmations(state['txid']) == 1, 'the trade did not confirm')
        owner_got = {'EVR': Decimal(0), gold: Decimal(0), COIN: Decimal(0)}
        sign = 1 if order.side == 'buy' else -1
        owner_got[gold] += sign * Decimal(quantity)
        owner_got[pair.quote_token] -= sign * total
        check(change(owner.address, owner_had) == owner_got, f'the owner got {change(owner.address, owner_had)}, not {owner_got}')
        taker_got = change(site.address, taker_had)
        fee = -taker_got['EVR'] - owner_got['EVR']
        check(0 < fee < MAX_FEE, f'whoever filled it paid a fee of {fee}')
        check(all(taker_got[coin] == -owner_got[coin] for coin in (gold, COIN)), f'whoever filled it got {taker_got}')
        fees.append(fee)
        order.refresh_from_db()
        check(order.held_quantity == 0, 'some of the order is still on hold')
        work()
        return state

    def unchanged(order):
        check(not MarketFillSettlement.objects.filter(status__in=MarketFillSettlement.OPEN_STATUSES).exists(), 'a fill is still open')
        now = LimitOrder.objects.get(pk=order.pk)
        for name in ('status', 'filled_quantity', 'held_quantity'):
            check(getattr(now, name) == getattr(order, name), f'the {name} of the order changed to {getattr(now, name)}')

    try:
        world.send_evr(world.operator, seller, Decimal('900'))
        world.mine()
        world.issue('main', gold, owner=seller, quantity='1000', units=2, reissuable=True)
        for number in (2, 3):
            site = SecondSite(node, relay, node.datadir / f'markets-site-{number}')
            sites.append(site)
            world.send_evr(world.operator, SimpleNamespace(address=site.address), Decimal('100'))
            world.mine()
            world.send_asset(world.operator, SimpleNamespace(address=site.address), COIN, Decimal('30'))
            world.mine()
        world.send_evr(world.operator, cheat, Decimal('50'))
        world.mine()
        one, two = sites
        two.ask('open_market', gold, 'EVR')  # it has this market itself, the first one doesn't

        # All four kinds of order, seen elsewhere and filled from there.
        for_evr = TradingPair.objects.create(base_token=gold, quote_token='EVR', network_mode=MODE)
        for_coin = TradingPair.objects.create(base_token=gold, quote_token=COIN, network_mode=MODE)
        sell, buy = place(seller, for_evr, 'sell', '1.25', '10'), place(buyer, for_evr, 'buy', '1.1', '8')
        coin_sell, coin_buy = place(seller, for_coin, 'sell', '0.5', '6'), place(buyer, for_coin, 'buy', '0.25', '4')
        expected = {
            f'{gold}/EVR': {'orders': [['buy', '1.1', '8'], ['sell', '1.25', '10']], 'last': None},
            f'{gold}/{COIN}': {'orders': [['buy', '0.25', '4'], ['sell', '0.5', '6']], 'last': None},
        }
        for site in sites:
            seen = site.ask('look_markets')
            check(seen == expected, f'another site shows {seen}')
        lies = node.rpc('getaddressutxos', {'addresses': [seller.address], 'assetName': gold})
        kinds = [node.rpc('gettxout', item['txid'], item['outputIndex'])['scriptPubKey']['type'] for item in lies]
        check(kinds == ['new_asset'], f'the new coin already moved: {kinds}')

        def see(pair, orders, last):
            for site in sites:
                seen = site.ask('look_markets')[str(pair)]
                check(seen == {'orders': orders, 'last': last}, f'another site shows {seen}, not {orders} and {last}')

        fill(one, sell, '4')
        see(for_evr, [['buy', '1.1', '8'], ['sell', '1.25', '6']], '1.25')
        fill(two, sell, '6')
        see(for_evr, [['buy', '1.1', '8']], '1.25')
        check(sell.status == 'filled' and sell.filled_quantity == 10, f'the order is {sell.status}')
        fill(one, buy, '3')
        see(for_evr, [['buy', '1.1', '5']], '1.1')
        fill(two, buy, '5')
        see(for_evr, [], '1.1')
        fill(one, coin_sell, '1.5')
        see(for_coin, [['buy', '0.25', '4'], ['sell', '0.5', '4.5']], '0.5')
        fill(two, coin_sell, '4.5')
        fill(one, coin_buy, '1')
        see(for_coin, [['buy', '0.25', '3']], '0.25')
        check(one.ask('chart', gold, COIN) == ['0.5', '0.5', '0.25'], f'the chart elsewhere has {one.ask("chart", gold, COIN)}')
        fill(two, coin_buy, '3')
        see(for_coin, [], '0.25')

        # The same seller has an item up for swap, held by the site. Neither gets in the way of the other.
        item, offer = listed(world, 'BESIDE', price='2')
        world.mine()
        order, vault = place(seller, for_evr, 'sell', '1.1', '3'), offer.hold.vault.address
        check(one.ask('look') == [[item, '2', 'EVR']], f'another site shows {one.ask("look")}')
        fill(two, order, '1')
        check((node.asset(vault, item), node.evr(vault)) == (1, 1), 'filling the order touched what is held')
        # Both are taken in the same block, from two sites.
        had = held(seller.address)
        two.ask('look_markets')
        check(one.ask('take', item) == 'asked', 'the swap was not asked for')
        check(is_asked(two.ask('take_order', gold, 'EVR', 'sell', '2')), 'the trade was not asked for')
        work()
        world.mine()
        check(one.ask('state', item) == ['completed', ''], f'the swap is {one.ask("state", item)}')
        check(two.ask('market_state')['status'] == 'completed', f'the trade is {two.ask("market_state")}')
        check_empty(world, offer.hold)
        check(node.asset(one.address, item) == 1, 'the item did not arrive')
        got = change(seller.address, had)
        check(got[gold] == -2, f'the seller gave {got[gold]}')
        back = got['EVR'] - Decimal('2') - Decimal('2.2')
        check(1 - MAX_FEE < back < 1, f'the seller got {back} EVR back besides both prices')
        work()
        see(for_evr, [], '1.1')

        # Two people want the same order at the same moment: one gets it, the other one pays nothing.
        def rush(order, quantity):
            pair, had = order.trading_pair, [held(site.address) for site in sites]
            for site in sites:
                site.ask('look_markets')
            for site in sites:
                check(is_asked(site.ask('take_order', pair.base_token, pair.quote_token, order.side, quantity)), 'not asked for')
            trades = OrderExecution.objects.count()
            work()
            check(OrderExecution.objects.count() == trades + 1, 'not exactly one trade was made')
            world.mine()
            states = [site.ask('market_state') for site in sites]
            late = 0 if states[1]['status'] == 'completed' else 1  # a note has whole seconds, so either can be first
            check(states[1 - late]['status'] == 'completed', f'they see {states}')
            check(states[late]['status'] == 'ended' and 'Nothing was paid.' in states[late]['error'], f'they see {states}')
            paid = change(sites[late].address, had[late])
            check(paid == dict.fromkeys(paid, 0), f'the one who was late paid {paid}')
            order.refresh_from_db()
            check((order.filled_quantity, order.held_quantity) == (Decimal(quantity), 0), 'the order was filled twice')
            work()
            return sites[late], states[late]['error']

        order = place(seller, for_evr, 'sell', '2', '2')
        _late, error = rush(order, '2')
        check('someone else was faster' in error or 'just used' in error, f'refused because: {error}')
        check(order.status == 'filled', f'the order is {order.status}')
        order = place(seller, for_evr, 'sell', '2', '10')
        check(len(node.rpc('getaddressutxos', {'addresses': [seller.address], 'assetName': gold})) == 1, 'more than one coin')
        late, error = rush(order, '3')
        check('Try again in a minute' in error, f'refused because: {error}')
        fill(late, order, '3')
        check(order.filled_quantity == 6, 'the second try did not count')

        # Looked at, then cancelled before the other person agreed.
        one.ask('look_markets')
        had = held(one.address)
        world.client(seller).post(f'/listings/dex/cancel-order/{order.pk}/')
        order.refresh_from_db()
        check(order.status == 'cancelled', 'the order was not cancelled')
        one.ask('take_order', gold, 'EVR', 'sell', '1')
        work()
        world.mine()
        state = one.ask('market_state')
        check(state['status'] == 'failed' and 'has ended' in state['error'], f'a cancelled order: {state}')
        check(change(one.address, had) == dict.fromkeys(had, 0), 'a cancelled order was paid')
        unchanged(order)
        see(for_evr, [], '2')

        # Two trades with the same buyer in one block: the change of the first pays for the second.
        buy = place(buyer, for_evr, 'buy', '1.5', '2')
        had = held(buyer.address)
        for site in sites:
            site.ask('look_markets')
            said = site.ask('take_order', gold, 'EVR', 'buy', '1')
            check(is_asked(said), f'the trade was not asked for: {said}')
            work()
        states = [site.ask('market_state') for site in sites]
        world.mine()
        check(all(state['status'] == 'completed' for state in states), f'they see {states}')
        check(change(buyer.address, had) == {'EVR': Decimal(-3), gold: Decimal(2), COIN: Decimal(0)}, 'the buyer got another amount')

        # Someone sells their coins elsewhere: their order fails for whoever still sees it, and is gone in the next note.
        world.send_asset(seller, cheat, gold, 5)
        world.mine()
        order = place(cheat, for_evr, 'sell', '3', '5')
        see(for_evr, [['sell', '3', '5']], '1.5')
        world.send_asset(cheat, seller, gold, 1)
        world.mine()
        had = held(one.address)
        said = one.ask('take_order', gold, 'EVR', 'sell', '5')
        check(len(said) == 1 and not is_asked(said), f'an order without its coins was taken: {said}')
        check(change(one.address, had) == dict.fromkeys(had, 0), 'an order without its coins was paid')
        forget()
        work()
        see(for_evr, [], '1.5')
        LimitOrder.objects.filter(pk=order.pk).update(status='cancelled')

        # Someone elsewhere repeats an order as theirs, or changes it.
        order = place(seller, for_evr, 'sell', '4', '5')
        see(for_evr, [['sell', '4', '5']], '1.5')
        event = [event for event in relay.events if str(order.share_id) in event['content']][-1]
        note, row = json.loads(event['content']), json.loads(event['content'])['orders'][0]
        relay.events.append({**event, 'content': event['content'].replace('"4"', '"0.01"')})
        stranger = nostr.new_key()
        empty = world.make_user('empty')  # signs its own order as it should, but holds nothing
        for name, orders in (
            ('copy', [row]), ('price', [[*row[:2], '0.01', *row[3:]]]), ('address', [[*row[:4], cheat.address, row[5]]]),
            ('empty', [[*row[:4], empty.address, '']]), ('last', []),
        ):
            changed = {**note, 'orders': orders, 'last': [note['last'][0], '0.01', note['last'][2]]}
            if name == 'empty':
                text = shared_markets._statement(nostr.public_key(stranger), MODE, gold, 'EVR', orders[0])
                orders[0][5] = node.rpc('signmessagewithprivkey', empty.wif, text)
            relay.events.append(nostr.make_event(
                stranger, event['kind'], json.dumps(changed), event['tags'], created_at=event['created_at'] + 1,
            ))
            see(for_evr, [['sell', '4', '5']], '1.5')
            stranger = nostr.new_key()

        # What a dishonest site could send for this order: 5 at 4 EVR.
        def sign(raw):
            return node.rpc('signrawtransaction', raw, None, [cheat.wif])['hex']

        def build(gives=5, pays=20):
            return wallet_rpc.create_raw_atomic_asset_evr_swap_transaction(
                seller_address=seller.address, buyer_address=cheat.address, asset_name=gold, asset_quantity=gives,
                payment_evr=Decimal(pays),
            )

        def altered(built, inputs=(), outputs=()):
            return wallet_rpc.create_raw_transaction([*built['inputs'], *inputs], [*built['outputs'], *outputs])

        def lies_at(address, name):
            coins = node.rpc('getaddressutxos', {'addresses': [address], 'assetName': name})
            coin = max(coins, key=lambda item: int(item['satoshis']))
            return {'txid': coin['txid'], 'vout': coin['outputIndex']}, Decimal(int(coin['satoshis'])) / 10 ** 8

        def is_evr(output, account):
            return account.address in output and not isinstance(output[account.address], dict)

        fair = build()
        evr, evr_amount = lies_at(seller.address, 'EVR')
        owner_token, _one = lies_at(seller.address, f'{gold}!')
        keeps_change = {**fair, 'outputs': [
            {cheat.address: output[seller.address]} if seller.address in output and not is_evr(output, seller) else output
            for output in fair['outputs']
        ]}
        waits, replaceable = (
            {**fair, 'inputs': [{**item, 'sequence': number} for item in fair['inputs']]} for number in (1, 0xfffffffd)
        )
        no_fee = {**fair, 'outputs': [
            {cheat.address: str(Decimal(str(output[cheat.address])) + fair['fee_evr'])}
            if is_evr(output, cheat) else output for output in fair['outputs']
        ]}
        check(no_fee['outputs'] != fair['outputs'] and keeps_change['outputs'] != fair['outputs'], 'nothing was changed')
        wrong = [
            ('5', sign(build(pays='19.99999999')['raw_tx']), 'does not match'),
            ('5', sign(build(gives=6)['raw_tx']), 'does not match'),
            ('5', sign(altered(keeps_change)), 'does not match'),
            ('5', sign(altered(fair, [evr], [{cheat.address: float(evr_amount)}])), 'not for sale'),
            ('5', sign(altered(fair, [owner_token], [{cheat.address: {'transfer': {f'{gold}!': 1}}}])), 'not for sale'),
            ('5', fair['raw_tx'], 'not signed'),
            ('5', sign(altered(waits)), 'not final'),
            ('5', sign(altered(replaceable)), 'not final'),
            ('5', sign(fair['raw_tx'][:-8] + '00100000'), 'not final'),
            ('5', sign(altered(no_fee)), 'did not accept'),
            ('5.01', sign(build(gives='5.01', pays='20.04')['raw_tx']), 'ended'),
            ('0.001', sign(fair['raw_tx']), 'decimal'),
            *(('5', raw, 'read') for raw in ('zz', '', 'ab' * 50, sign(fair['raw_tx'])[:-20], None, 5, ['ab'], 'ab' * 30_000)),
            *((quantity, sign(fair['raw_tx']), 'read') for quantity in ('-5', '0', '5e0', 'NaN', '', None, 5, ['5'])),
        ]

        def refuse(order, cases):
            owner = seller if order.user == seller.user else buyer
            had = held(owner.address), held(cheat.address)
            for number, (quantity, raw, reason) in enumerate(cases):
                try:
                    shared_markets.settle(str(order.share_id), quantity, raw)
                except shared_swaps.SharedSwapError as exc:
                    check(reason in str(exc), f'wrong half {number} was refused because: {exc}')
                else:
                    raise CheckFailed(f'wrong half {number}, which should fail on {reason!r}, was signed')
                unchanged(order)
            check(node.rpc('getrawmempool') == [], 'something was sent')
            world.mine()
            check((held(owner.address), held(cheat.address)) == had, 'a refused trade moved something')

        refuse(order, wrong)
        LimitOrder.objects.filter(pk=order.pk).update(status='cancelled')
        order = place(buyer, for_evr, 'buy', '2.5', '2')
        fair = wallet_rpc.create_raw_atomic_evr_asset_swap_transaction(buyer.address, cheat.address, gold, 2, Decimal(5))
        dear = wallet_rpc.create_raw_atomic_evr_asset_swap_transaction(buyer.address, cheat.address, gold, 2, Decimal('5.00000001'))
        few = wallet_rpc.create_raw_atomic_evr_asset_swap_transaction(buyer.address, cheat.address, gold, 1, Decimal(5))
        keeps_change = {**fair, 'outputs': [
            {cheat.address: output[buyer.address]} if is_evr(output, buyer) else output
            for output in fair['outputs']
        ]}
        coin, coin_amount = lies_at(buyer.address, COIN)
        refuse(order, [
            ('2', sign(dear['raw_tx']), 'does not match'), ('2', sign(few['raw_tx']), 'does not match'),
            ('2', sign(altered(keeps_change)), 'does not match'),
            ('2', sign(altered(fair, [coin], [{cheat.address: {'transfer': {COIN: float(coin_amount)}}}])), 'not for sale'),
            ('2', fair['raw_tx'], 'not signed'),
        ])
        # The fair one goes through, so nothing else was wrong with the others.
        had = held(buyer.address)
        shared_markets.settle(str(order.share_id), '2', sign(fair['raw_tx']))
        world.mine()
        check(change(buyer.address, had) == {'EVR': Decimal(-5), gold: Decimal(2), COIN: Decimal(0)}, 'the buyer got another amount')

        # The trade was made, but the answer about it got lost.
        order = place(seller, for_evr, 'sell', '5', '2')
        one.ask('look_markets')
        one.ask('take_order', gold, 'EVR', 'sell', '1')
        before = len(relay.events)
        work()
        relay.events[before:] = [event for event in relay.events[before:] if event['kind'] != nostr.KIND_MESSAGE]
        check(one.ask('market_state')['status'] == 'asked', 'it knows without an answer')
        world.mine()
        check(one.ask('market_state', True)['status'] == 'completed', f'whoever filled it sees {one.ask("market_state")}')
        work()

        # No answer at all. The other side could finish the trade until it is withdrawn.
        for order in (order, place(buyer, for_coin, 'buy', '0.25', '2')):
            pair, owner = order.trading_pair, seller if order.side == 'sell' else buyer
            order.refresh_from_db()
            two.ask('look_markets')
            had, owner_had = held(two.address), held(owner.address)
            said = two.ask('take_order', gold, pair.quote_token, order.side, '1')
            check(is_asked(said), f'the trade was not asked for: {said}')
            state = two.ask('market_state', True)
            check(state['status'] == 'unanswered', f'whoever waits sees {state}')
            done = node.rpc('signrawtransaction', state['half'], None, [owner.wif])
            check(done['complete'] and node.rpc('testmempoolaccept', [done['hex']])[0]['allowed'], 'the half was no good')
            said = two.ask('withdraw')
            check('withdrawn' in str(said), f'withdrawing says {said}')
            work()  # the other side reads the request only now
            unchanged(order)
            world.mine()
            try:
                node.rpc('sendrawtransaction', done['hex'])
            except RuntimeError as exc:
                check('inputs' in str(exc).lower(), f'refused because: {exc}')
            else:
                raise CheckFailed('a withdrawn trade could still be sent')
            check(two.ask('market_state')['status'] == 'withdrawn', f'whoever withdrew sees {two.ask("market_state")}')
            paid = change(two.address, had)
            check(-MAX_FEE < paid.pop('EVR') < 0 and not any(paid.values()), 'withdrawing cost more than its fee')
            check(held(owner.address) == owner_had, 'a withdrawn trade moved something')
        fill(two, order, '1')

        # The node takes a trade, but this site doesn't hear it. The amount stays on hold until the trade is found.
        def lose_reply(url, *args, **kwargs):
            REAL_POST(url, *args, **kwargs)
            raise requests.exceptions.ReadTimeout('e2e: reply lost')

        LimitOrder.objects.filter(trading_pair=for_evr).exclude(status='filled').update(status='cancelled')
        order = place(seller, for_evr, 'sell', '5', '3')
        two.ask('look_markets')
        two.ask('take_order', gold, 'EVR', 'sell', '1')
        with (
            broadcast_fault(0, lose_reply) as fault,
            patch('Wallet.rpc.lookup_transaction', return_value=wallet_rpc.TRANSACTION_UNKNOWN),
        ):
            work()
        order.refresh_from_db()
        check(fault.fired and (order.held_quantity, order.filled_quantity) == (1, 0), 'the amount is not on hold')
        world.mine()
        check(two.ask('market_state')['status'] == 'completed', 'whoever filled it does not see that it worked')
        MarketFillSettlement.objects.filter(status='uncertain').update(created_at=timezone.now() - timedelta(minutes=3))
        work()
        order.refresh_from_db()
        check((order.held_quantity, order.filled_quantity) == (0, 1), 'the trade was not found again')
        page = world.client(seller).get(reverse('my_orders')).content.decode()
        check('Someone on another DeFi Tome site' in page, 'the owner does not see the trade')
        LimitOrder.objects.filter(pk=order.pk).update(status='cancelled')

        # An owner whose EVR leaves almost nothing over, which the network won't send: never less than agreed.
        exact = world.make_user('exact')
        world.send_evr(world.operator, exact, Decimal('3.000001'))
        world.mine()
        order = _create_reserved_limit_order(exact.user, for_evr, 'buy', Decimal('1.5'), Decimal(2))
        work()
        one.ask('look_markets')
        check(is_asked(one.ask('take_order', gold, 'EVR', 'buy', '2')), 'the trade was not asked for')
        work()
        world.mine()
        check(one.ask('market_state')['status'] == 'completed', f'whoever filled it sees {one.ask("market_state")}')
        check(node.asset(exact.address, gold) == 2, 'the owner got another amount')
        check(node.evr(exact.address) == Decimal('0.00000546'), f'the owner has {node.evr(exact.address)} EVR left')

        # On the trading page of a market that is only elsewhere, an amount leads to the best order.
        LimitOrder.objects.filter(status='pending').update(status='cancelled')
        BalanceLock.objects.filter(limit_order__status='cancelled').update(status='released')
        near, far = place(seller, for_coin, 'sell', '0.5', '2'), place(seller, for_coin, 'sell', '0.6', '2')
        one.ask('look_markets')
        check(one.ask('go_to_best_offer', gold, COIN, 'buy', '1.5') == ['0.5', '1.5'], 'not the best order')
        check(one.ask('go_to_best_offer', gold, COIN, 'buy', '9') == ['0.5', '2'], 'more than the order has')
        # An own price opens the market there, and this site sees the order.
        said = one.ask('name_price', gold, COIN, 'buy', '0.2', '5')
        world.mine()
        one.ask('look_markets')
        work()
        found = [(order.side, order.price, order.quantity) for order in shared_markets.current_orders(MODE, gold, COIN)]
        check(found == [('buy', Decimal('0.2'), Decimal(5))], f'this site sees {found}, and the other one said {said}')
        LimitOrder.objects.filter(pk__in=[near.pk, far.pk]).update(status='cancelled')

        # Everything at once, also what was added to the coin later and never moved.
        built = wallet_rpc.create_raw_asset_operation_transaction(
            from_address=seller.address, operation_address=seller.address,
            operation_payload={'_reissue_asset': {
                'asset_name': gold, 'asset_quantity': 5, 'reissuable': True, 'ipfs_hash': '',
            }},
            burn_amount_evr=Decimal(100), burn_address=wallet_rpc._resolve_burn_address('reissue_or_remint_asset'),
            authorization_asset_name=f'{gold}!',
            owner_token_change_output=(seller.address, {'transfer': {f'{gold}!': 1.0}}),
        )
        wallet_rpc.sign_and_broadcast_raw_transaction(built['raw_tx'], [seller.wif])
        world.mine()
        BalanceLock.objects.filter(limit_order__status='cancelled').update(status='released')
        everything = str(node.asset(seller.address, gold))
        fill(two, place(seller, for_evr, 'sell', '0.01', everything), everything)
        check(node.asset(seller.address, gold) == 0, 'the owner has something left')

        text = json.dumps(relay.events)
        secret = [seller.wif, buyer.wif, '"tx"', '"half"', state['half'], 'seller', 'operator', 'e2e-only']
        check(not any(word in text for word in secret), 'the relay saw something private')
        check(not any(f'"{name}"' in event['content'] for event in relay.events for name in ('buyer', 'other', 'empty', 'exact')),
              'the relay saw a username')
    finally:
        settings.EVRLIGHT_RELAYS = []
        for order in LimitOrder.objects.filter(status__in=('pending', 'partial')):
            LimitOrder.objects.filter(pk=order.pk).update(status='cancelled')
        for site in sites:
            site.stop()
        relay.shutdown()
        relay.server_close()
    return f'{len(fees)} trades, each paid for with {min(fees)} to {max(fees)} EVR in fees'


SCENARIOS = {
    'transfer': scenario_transfer,
    'issue': scenario_issue,
    'explorer': scenario_explorer,
    'create': scenario_create,
    'new-account': scenario_new_account,
    'swap-evr': scenario_swap_evr,
    'swap-asset': scenario_swap_asset,
    'lowercase-tag': scenario_lowercase_tag,
    'held': scenario_held,
    'same-block': scenario_same_block,
    'replace-wallet': scenario_replace_wallet,
    'double-spend': scenario_double_spend,
    'node-stopped': scenario_node_stopped,
    'reply-lost': scenario_reply_lost,
    'restart': scenario_restart,
    'expired': scenario_expired,
    'announce': scenario_announce,
    'own-fees': scenario_own_fees,
    'dealer-fees': scenario_dealer_fees,
    'other-sites': scenario_other_sites,
    'other-markets': scenario_other_markets,
}


def run(world, names):
    failures = 0
    for name in names:
        scenario = SCENARIOS[name]
        world.metadata.clear()  # a file that an earlier scenario attached
        try:
            detail = scenario(world)
            outcome = 'PASS'
        except Exception as exc:
            failures += 1
            outcome, detail = 'FAIL', f'{type(exc).__name__}: {exc}'
            if not isinstance(exc, CheckFailed) or os.environ.get('E2E_TRACE'):
                traceback.print_exc()
        print(f'{outcome}  {name:<13} {scenario.__doc__.splitlines()[0]}' + (f'\n      {detail}' if detail else ''), flush=True)
        # Leave the next scenario a running node and an empty mempool.
        if world.node.process.poll() is not None:
            world.node.start()
        world.mine()
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--evrmored', default=shutil.which('evrmored'), help='Path to the evrmored binary.')
    parser.add_argument('--only', help=f'Comma-separated scenarios from: {", ".join(SCENARIOS)}')
    parser.add_argument('--mainnet', action='store_true', help='Run as with real coins. Needs the patched node.')
    options = parser.parse_args()
    if not options.evrmored or not os.access(options.evrmored, os.X_OK):
        parser.error('evrmored was not found; pass --evrmored /path/to/evrmored')
    names = options.only.split(',') if options.only else list(SCENARIOS)
    unknown = [name for name in names if name not in SCENARIOS]
    if unknown:
        parser.error(f'unknown scenario: {", ".join(unknown)}')

    workdir = Path(tempfile.mkdtemp(prefix='tome-e2e-'))
    node = Node(options.evrmored, workdir)
    try:
        node.start()
        node.check_network()
        configure_django(node, workdir)
        world = None
        with (
            patch('Media.kubo_api.KuboAPIUploader.upload_bytes', return_value=SimpleNamespace(cid=STUB_CID, name='e2e')),
            patch('Media.kubo_api.KuboAPIUploader.download_json', side_effect=lambda *a, **k: world.metadata['payload']),
        ):
            world = World(node)
            setup_chain(world)
            failures = run(world, names)
        print(f'\n{len(names) - failures} of {len(names)} scenarios passed')
        return 1 if failures else 0
    finally:
        node.stop()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
