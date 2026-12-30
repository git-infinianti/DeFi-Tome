"""Both networks in memory, for testing trades without any node."""
from contextlib import contextmanager
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase

from DeFi.models import OfferHold
from Lightning import buyer, chain, lnd, nostr, seller
from Lightning.models import LightningListing
from Lightning.relays import Exchange
from Tome.rpc_client import get_current_network_mode
from Wallet.models import UserWallet, WalletAddress

from .test_bolt11 import field, make, words


def make_invoice(payment_hash, sats, prefix='tb', final_cltv=60):
    return make(f'ln{prefix}{sats * 10}n', hash_field=False, fields=[
        field('p', words(bytes.fromhex(payment_hash))), field('c', [final_cltv >> 5, final_cltv & 31]),
    ])


class FakeChain:
    """The Evrmore side. Each lock address has at most one funding, which is opened at most once."""

    def __init__(self):
        self.height = 1000
        self.fundings, self.spends = {}, {}
        self.made = {}              # signed transaction: what sending it does
        self.known = {}             # txid: confirmations
        self.sent = []              # every signed transaction handed over, also refused ones
        self.trouble = []           # raised by the next sends, in order
        self.on_submit = lambda signed: None

    def _make(self, effect):
        number = len(self.made) + 1
        signed, txid = f'signed-{number}', f'{number:064x}'
        self.made[signed] = (txid, effect)
        return {'signed': signed, 'txid': txid, 'fee': Decimal('0.01')}

    def build_funding(self, user, address, asset, quantity, evr, hold=None):
        return self._make(lambda txid: self.fundings.update({address: (txid, asset, quantity, evr)}))

    def build_collect(self, funding, asset, quantity, script, key, preimage, destination, evr_to=None):
        self.collected_to = destination, evr_to
        return self._make(lambda txid: self.spends.update({funding.txid: (txid, preimage)}))

    def build_refund(self, funding, asset, quantity, script, key, timelock, destination):
        return self._make(lambda txid: self.spends.update({funding.txid: (txid, None)}))

    def submit(self, signed):
        self.on_submit(signed)
        self.sent.append(signed)
        if self.trouble:
            raise self.trouble.pop(0)
        txid, effect = self.made[signed]
        self.known.setdefault(txid, 0)
        effect(txid)

    def find_funding(self, address, asset, quantity, evr):
        found = self.fundings.get(address)
        if found and found[1:] == (asset, quantity, evr):
            return chain.Funding(found[0], 0, 1, int(evr * 10 ** 8), self.known[found[0]])
        return None

    def read_funding(self, txid, address, asset, quantity, evr):
        found = self.find_funding(address, asset, quantity, evr)
        return found if found and found.txid == txid else None

    def find_spend(self, funding):
        found = self.spends.get(funding.txid)
        return found and chain.Spend(found[0], self.known[found[0]], found[1])

    def confirmations(self, txid):
        return self.known.get(txid)

    def mine(self, blocks=1):
        self.height += blocks
        self.known = {txid: count + blocks for txid, count in self.known.items()}

    def lock(self, record, quantity=None):
        """The seller elsewhere locks the asset for a purchase."""
        self.submit(self.build_funding(
            None, record.lock_address, record.asset_name, quantity or record.quantity, record.evr_bundle,
        )['signed'])

    def collect(self, sale, preimage):
        """The buyer elsewhere collects the asset, whatever the seller has just sent."""
        funding = self.fundings[sale.lock_address][0]
        self.submit(self._make(lambda txid: self.spends.update({funding: (txid, preimage)}))['signed'])


class FakeNode:
    """A seller's Lightning node."""

    def __init__(self, url='https://node.example'):
        self.place = self.url = url
        self.states, self.sats, self.trouble = {}, {}, None
        self.network, self.hold_blocks, self.prefix = 'testnet4', 60, 'tb'

    def details(self):
        return {'url': self.url, 'macaroon_hex': 'ab' * 30, 'certificate_pem': '', 'allow_private': False}

    def info(self):
        return lnd.NodeInfo('node', '02', self.network, True)

    def add_hold_invoice(self, payment_hash, sats, memo, expiry_seconds, cltv_expiry):
        self.states[payment_hash], self.sats[payment_hash] = 'OPEN', sats
        return make_invoice(payment_hash, sats, self.prefix, cltv_expiry)

    def pay(self, record):
        self.states[record.payment_hash] = 'ACCEPTED'

    def lookup(self, payment_hash):
        if self.trouble:
            raise self.trouble
        state = self.states.get(payment_hash)
        held = state == 'ACCEPTED'
        return state and lnd.InvoiceState(
            state, self.sats[payment_hash], 5000 + self.hold_blocks if held else 0, 5000 if held else 0,
        )

    def settle(self, preimage):
        if self.trouble:
            raise self.trouble
        payment_hash = sha256(bytes.fromhex(preimage)).hexdigest()
        if payment_hash not in self.states:
            raise lnd.LndUnavailable('No such invoice.')
        if self.states[payment_hash] not in ('ACCEPTED', 'SETTLED'):
            raise lnd.LndRefused('Too late.')
        self.states[payment_hash] = 'SETTLED'

    def cancel(self, payment_hash):
        if self.trouble:
            raise self.trouble
        if self.states.get(payment_hash) == 'SETTLED':
            raise lnd.LndRefused('Already kept.')
        if payment_hash in self.states:
            self.states[payment_hash] = 'CANCELED'


class FakeRelay:
    """Hands out every event it has, wanted or not, and keeps what is published apart."""

    def __init__(self):
        self.events, self.published = [], []

    def exchange(self, events, filters, timeout=8):
        self.published += events
        found = sorted(self.events, key=lambda event: (-event['created_at'], event['id'])) if filters else []
        return Exchange(found, {event['id'] for event in events})


class TradeTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.anna = User.objects.create_user('anna')
        self.ben = User.objects.create_user('ben')
        self.chain, self.node, self.relay = FakeChain(), FakeNode(), FakeRelay()
        self.balances = {'GOLD': Decimal(10), 'EVR': Decimal(100)}
        for name in ('build_funding', 'build_collect', 'build_refund', 'submit', 'find_funding', 'read_funding',
                     'find_spend', 'confirmations'):
            self.stand_in(f'Lightning.chain.{name}', getattr(self.chain, name))
        self.stand_in('Lightning.chain.height', lambda: self.chain.height)
        self.stand_in('Lightning.chain.asset_units', lambda name: 0)
        self.nodes = {self.node.url: self.node}
        self.stand_in('Lightning.lnd.node_for', lambda user: self.node)
        self.stand_in('Lightning.lnd.LndClient', lambda url, *args, **options: self.nodes[url])
        self.stand_in('Lightning.relays.exchange', self.relay.exchange)
        self.stand_in('Lightning.relays.is_configured', lambda: True)
        self.stand_in('Lightning.seller.balance', lambda addresses, coin: self.balances[coin])
        for module in ('seller', 'buyer'):
            self.stand_in(f'Lightning.{module}.user_party', lambda user: SimpleNamespace(change=f'home of {user}'))
        # What moves to and from the address of an offer is tested in DeFi/tests_holds.py.
        self.at_hold = {'GOLD': Decimal(5), 'EVR': Decimal(1)}
        self.stand_in('DeFi.holds.check', lambda user, asset, quantity: None)
        self.stand_in('DeFi.holds.new_vault', self.new_vault)
        self.stand_in('DeFi.holds.deposit', self.deposit)
        self.stand_in('DeFi.holds.held', lambda hold, coin: self.at_hold[coin])
        self.stand_in('DeFi.holds.try_step', lambda hold: None)
        self.stand_in('DeFi.holds.work', lambda: None)

    def new_vault(self):
        number = WalletAddress.objects.count()
        wallet, _created = UserWallet.objects.get_or_create(
            user=User.objects.get_or_create(username='system')[0], defaults={'name': 'x', 'entropy': '00' * 16},
        )
        return WalletAddress.objects.create(
            wallet=wallet, address=f'vault {number}', wif='key', account=0, index=number,
            network_mode=get_current_network_mode(),
        )

    def deposit(self, hold):
        hold.status = OfferHold.OPEN
        hold.save()

    def stand_in(self, target, replacement):
        patcher = patch(target, replacement)
        self.addCleanup(patcher.stop)
        patcher.start()

    def make_listing(self, **changes):
        return LightningListing.objects.create(**{
            'seller': self.anna, 'asset_name': 'GOLD', 'price_sats': 1000, 'min_quantity': 1, 'max_quantity': 5,
            'offer_id': nostr.new_key(), 'refund_key': chain.new_key()[0], 'nostr_key': nostr.new_key(), **changes,
        })

    def buy(self, listing=None, quantity=2):
        """A purchase on this site, where both sides are ours."""
        return buyer.buy_listing(self.ben, listing or self.make_listing(), quantity)

    def make_order(self, listing, preimage='11' * 32, quantity=2, **changes):
        """What a buyer elsewhere asks for."""
        order = {
            'offer_id': listing.offer_id, 'asset_amount': quantity, 'timelock': self.chain.height + 100,
            'hash': sha256(bytes.fromhex(preimage)).hexdigest(), 'pubkey': chain.new_key()[1], **changes,
        }
        script = chain.lock_script(
            order['hash'], order['pubkey'], chain.public_key(listing.refund_key), order['timelock'],
        )
        return {'script_address': chain.lock_address(script), **order}

    def paid_sale(self, listing=None, preimage='11' * 32):
        """A sale to a buyer elsewhere, whose payment is held."""
        listing = listing or self.make_listing()
        listing.refresh_from_db()
        sale = seller.accept_order(listing, self.make_order(listing, preimage))
        self.node.pay(sale)
        return sale

    @contextmanager
    def assert_refused(self, words=''):
        with self.assertRaisesRegex(chain.LightningError, words):
            yield

    def assert_status(self, record, status):
        record.refresh_from_db()
        self.assertEqual(record.status, status, record.error)
