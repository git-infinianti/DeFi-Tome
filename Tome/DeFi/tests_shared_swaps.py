"""Swaps between copies of the site: what is believed, and what the seller's key signs."""
import json
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from Lightning import nostr
from Settings.networks import set_site_network
from User.testing import confirm_password_recently
from Wallet.models import WalletAddress

from . import shared_swaps
from .models import OfferHold, P2PSwapTransaction, SharedSwap, SharedSwapTrade, SwapOffer
from .settlement_recovery import complete_swap_settlement

ADDRESS, BUYER = 'mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8', 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn'
TXID = 'ab' * 32


class FakeNode:
    """Answers like the site's node. Unknown calls fail, as they should be noticed."""

    def __init__(self):
        self.balances = {ADDRESS: {'ART#One': 1}}
        self.assets = {'GOLD': {'name': 'GOLD', 'units': 2}}
        self.outputs = {}
        self.swap = {}
        self.is_away = False
        self.is_signed = True
        self.asked = []

    def __getattr__(self, method):
        def call(*args):
            self.asked.append(method)
            if self.is_away:
                raise ConnectionError('away')
            return getattr(self, f'on_{method}')(*args)
        if method.startswith('on_'):
            raise AttributeError(method)
        return call

    def on_listassetbalancesbyaddress(self, address):
        return self.balances.get(address, {})

    def on_verifymessage(self, address, proof, text):
        return proof == f'{address} signed {hash(text)}'

    def on_getassetdata(self, name):
        return self.assets.get(name)

    def on_decoderawtransaction(self, raw):
        return self.swap

    def on_gettxout(self, txid, position, include_mempool):
        return self.outputs.get((txid, position))

    def on_signrawtransaction(self, raw, _inputs, keys, _kind):
        return {'hex': raw + 'ff', 'complete': self.is_signed}


def evr(address, value):
    return {'value': value, 'scriptPubKey': {'type': 'pubkeyhash', 'addresses': [address]}}


def asset(address, name, amount, value=0):
    return {'value': value, 'scriptPubKey': {
        'type': 'transfer_asset', 'addresses': [address], 'asset': {'name': name, 'amount': amount},
    }}


@override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
class SharedSwapCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.node = FakeNode()
        self.enterContext(patch.object(shared_swaps, 'RPC', self.node))
        self.key = nostr.new_key()
        self.site = nostr.public_key(self.key)
        self.ann = User.objects.create_user('ann', password='x')
        self.ben = User.objects.create_user('ben', password='x')

    def event(self, age=0, key=None, signed_for=None, tag=None, **changes):
        offer = {
            'v': 1, 'id': '11111111-1111-4111-8111-111111111111', 'network': 'testnet', 'item': 'ART#One',
            'want': 'EVR', 'price': '12.5', 'address': ADDRESS, 'expires': int(time.time()) + 3600, **changes,
        }
        offer.setdefault(
            'proof', f"{offer['address']} signed {hash(shared_swaps._statement(offer, signed_for or self.site))}",
        )
        return nostr.make_event(
            key or self.key, shared_swaps.KIND_SWAP, json.dumps(offer),
            [['d', tag or shared_swaps._tag(offer['id'])], ['t', shared_swaps.TOPIC]], time.time() - age,
        )

    def offer(self, **changes):
        return SwapOffer.objects.create(**{
            'initiator': self.ann, 'offer_token': 'ART#One', 'offer_amount': 1, 'request_token': 'EVR',
            'request_amount': Decimal('12.5'), 'expires_at': timezone.now() + timedelta(days=1), **changes,
        })


class BelievingTests(SharedSwapCase):
    def shown(self):
        return [swap.item for swap in shared_swaps.current('testnet')]

    def test_a_true_offer_is_shown_until_it_ends(self):
        shared_swaps.remember([self.event(age=60)])
        self.assertEqual(self.shown(), ['ART#One'])
        self.assertFalse(shared_swaps.current('mainnet').exists())
        ended = nostr.make_event(
            self.key, shared_swaps.KIND_SWAP, '{"ended":true}',
            [['d', 'defi-tome/swap/11111111-1111-4111-8111-111111111111']], time.time() - 30,
        )
        shared_swaps.remember([ended])
        self.assertEqual(self.shown(), [])
        shared_swaps.remember([self.event(age=45)])  # older than the end
        self.assertEqual(self.shown(), [])

    def test_an_offer_that_stands_until_it_is_taken_down(self):
        hold = OfferHold(status='open', vault=WalletAddress(address=ADDRESS, wif='the key of the offer'))
        with patch.object(shared_swaps, '_holds', return_value=True), \
                patch.object(self.node, 'on_signmessagewithprivkey', create=True) as sign:
            sign.side_effect = lambda wif, text: f'{ADDRESS} signed {hash(text)}'
            offer = self.offer(expires_at=None)
            offer.hold = hold
            event = shared_swaps._offer_event(offer)
        self.assertEqual(sign.call_args.args[0], 'the key of the offer')
        content = json.loads(event['content'])
        self.assertEqual(content['address'], ADDRESS)
        # Older copies want an end date within 366 days.
        self.assertLess(content['expires'], time.time() + 366 * 86400)
        for expires, has_end in ((content['expires'], False), (int(time.time()) + 365 * 86400 - 60, True)):
            SharedSwap.objects.all().delete()
            shared_swaps.remember([self.event(expires=expires)])
            self.assertEqual(self.shown(), ['ART#One'])
            self.assertEqual(SharedSwap.objects.get().expires_at is not None, has_end)

    def test_an_offer_that_is_no_longer_repeated_disappears(self):
        shared_swaps.remember([self.event(age=60)])
        SharedSwap.objects.update(seen_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self.shown(), [])

    def test_false_offers(self):
        for name, event in {
            'not the holder': self.event(address=BUYER),
            'copied from another site': self.event(signed_for=nostr.public_key(nostr.new_key())),
            'forged': self.event(proof='nothing'),
            'unknown coin': self.event(want='SILVER'),
            'too many decimals for the coin': self.event(want='GOLD', price='1.125'),
            'a number of another offer': self.event(tag='defi-tome/swap/other'),
            'from the future': self.event(age=-3600),
        }.items():
            with self.subTest(name):
                shared_swaps.remember([event])
                self.assertFalse(SharedSwap.objects.exists())
        shared_swaps.remember([self.event(want='GOLD', price='1.25')])
        self.assertEqual(self.shown(), ['ART#One'])

    def test_offers_that_make_no_sense_never_reach_the_node(self):
        for changes in (
            {'v': 2}, {'extra': 1}, {'network': 'regtest'}, {'item': 'GOLD'}, {'item': 'ART#One<b>'}, {'price': '0'},
            {'price': '-1'}, {'price': '1e3'}, {'price': '99999999999'}, {'want': 'ART#One'},
            {'want': 'OTHER#Two'}, {'want': '$SECURITY'}, {'expires': int(time.time()) - 1}, {'expires': 10 ** 12},
            {'expires': 1.5}, {'address': '<script>'}, {'id': '1'},
        ):
            with self.subTest(changes), self.assertRaises(shared_swaps.SharedSwapError):
                shared_swaps.parse_offer(self.event(**changes)['content'])
        shared_swaps.remember([self.event(price='0')])
        self.assertEqual(self.node.asked, [])

    def test_a_silent_node_is_left_alone_for_a_while(self):
        self.node.is_away = True
        events = [self.event(), self.event(key=nostr.new_key())]
        shared_swaps.remember(events)
        self.assertEqual(len(self.node.asked), 1)
        self.node.is_away = False
        cache.clear()
        shared_swaps.remember(events)
        self.assertEqual(self.shown(), ['ART#One'])

    def test_own_offers_are_not_someone_elses(self):
        key = shared_swaps.site_key()
        shared_swaps.remember([self.event(key=key, signed_for=nostr.public_key(key))])
        self.assertFalse(SharedSwap.objects.exists())


class SellerTests(SharedSwapCase):
    """A stranger's half of a swap, before the seller's key touches it."""

    def setUp(self):
        super().setUp()
        self.swap = self.offer()
        self.node.outputs = {
            ('item', 0): asset(ADDRESS, 'ART#One', 1), ('coins', 0): evr(ADDRESS, 500), ('buyer', 0): evr(BUYER, 20),
            ('other', 0): asset(ADDRESS, 'GOLD', 50), ('heavy', 0): asset(ADDRESS, 'ART#One', 1, value=3),
        }
        self.half(['item', 'buyer'], [asset(BUYER, 'ART#One', 1), evr(ADDRESS, 12.5), evr(BUYER, 7.4)])
        for target, answer in {
            'DeFi.views._get_user_primary_address': ADDRESS, 'DeFi.views._derive_user_wif_for_address': 'key',
            'DeFi.views._get_available_token_amount': 1, 'DeFi.shared_swaps.signed_transaction_id': TXID,
        }.items():
            self.enterContext(patch(target, return_value=answer))
        self.submit = self.enterContext(patch('DeFi.shared_swaps.submit_signed_transaction', return_value=TXID))

    def half(self, spends, outputs):
        self.node.swap = {
            'vin': [{'txid': name, 'vout': 0, 'sequence': 0xffffffff} for name in spends], 'vout': outputs, 'locktime': 0,
        }

    def settle(self):
        return shared_swaps.settle(str(self.swap.reconciliation_id), 'aa')

    def test_a_fair_swap_is_finished(self):
        self.assertEqual(self.settle(), TXID)
        self.swap.refresh_from_db()
        self.assertEqual((self.swap.status, self.swap.settlement_txid), ('completed', TXID))
        self.assertIsNone(P2PSwapTransaction.objects.get().counterparty)
        with self.assertRaisesMessage(shared_swaps.SharedSwapError, 'taken by someone else'):
            self.settle()
        self.submit.assert_called_once()

    def test_unfair_swaps_are_never_signed(self):
        fair = [asset(BUYER, 'ART#One', 1), evr(ADDRESS, 12.5)]
        for name, spends, outputs in (
            ('too cheap', ['item', 'buyer'], [fair[0], evr(ADDRESS, 12.4)]),
            ('paid to someone else', ['item', 'buyer'], [fair[0], evr(BUYER, 12.5)]),
            ('paid with another coin', ['item', 'buyer'], [fair[0], asset(ADDRESS, 'GOLD', 12.5)]),
            ("spends the seller's EVR", ['item', 'coins'], fair),
            ("spends the seller's coins", ['item', 'other', 'buyer'], fair),
            ('takes nothing', ['buyer'], fair),
            ('keeps the EVR that lies with the item', ['heavy', 'buyer'], fair),
            ('already spent', ['item', 'gone'], fair),
            ('paid into a script', ['item', 'buyer'], [fair[0], {'value': 12.5, 'scriptPubKey': {
                'type': 'scripthash', 'addresses': [ADDRESS],
            }}]),
        ):
            with self.subTest(name):
                self.half(spends, outputs)
                with self.assertRaises(shared_swaps.SharedSwapError):
                    self.settle()
        for name, change in (('waits', {'locktime': 500}), ('can be replaced', {'vin': [{'txid': 'item', 'sequence': 1}]})):
            with self.subTest(name):
                self.half(['item', 'buyer'], fair)
                self.node.swap.update(change)
                with self.assertRaisesMessage(shared_swaps.SharedSwapError, 'not final'):
                    self.settle()
        self.assertNotIn('signrawtransaction', self.node.asked)
        self.swap.refresh_from_db()
        self.assertEqual(self.swap.status, 'pending')

    def test_offers_that_can_not_be_taken_from_outside(self):
        for changes in (
            {'status': 'cancelled'}, {'counterparty': self.ben}, {'expires_at': timezone.now()}, {'network_mode': 'mainnet'},
        ):
            with self.subTest(changes):
                self.swap = self.offer(**changes)
                with self.assertRaises(shared_swaps.SharedSwapError):
                    self.settle()
        self.assertEqual(self.node.asked, [])

    def test_real_coins_only_while_the_site_is_on_the_main_network(self):
        self.swap = self.offer(network_mode='mainnet')
        with self.assertRaises(shared_swaps.SharedSwapError):
            self.settle()
        set_site_network('mainnet')
        with self.settings(MAINNET_BROADCAST_ENABLED=False), self.assertRaises(shared_swaps.SharedSwapError):
            self.settle()
        self.assertEqual(self.node.asked, [])
        self.assertEqual(self.settle(), TXID)
        # And no test coins then.
        self.swap = self.offer()
        with self.assertRaises(shared_swaps.SharedSwapError):
            self.settle()

    def test_a_half_without_the_buyers_signature(self):
        self.node.is_signed = False
        with self.assertRaisesMessage(shared_swaps.SharedSwapError, 'not signed'):
            self.settle()
        self.submit.assert_not_called()

    def test_a_refused_swap_goes_back_on_offer(self):
        self.submit.side_effect = Exception('missing inputs')
        with self.assertRaises(shared_swaps.SharedSwapError):
            self.settle()
        self.swap.refresh_from_db()
        self.assertEqual((self.swap.status, self.swap.settlement_signed_tx), ('pending', ''))


class PageTests(SharedSwapCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ben)
        confirm_password_recently(self.client)
        self.shared = SharedSwap.objects.create(
            site=self.site, offer_id='1', network_mode='testnet', item='ART#One', want='EVR', price=Decimal('12.5'),
            address=ADDRESS, expires_at=timezone.now() + timedelta(days=1), seen_at=timezone.now(),
        )
        self.url = reverse('accept_shared_swap', args=[self.shared.pk])

    def test_shown_among_the_swaps(self):
        self.assertContains(self.client.get(reverse('available_swap_offers')), self.url)
        self.assertNotContains(self.client.get(reverse('available_swap_offers') + '?pay=bitcoin'), self.url)
        self.assertContains(self.client.get(reverse('home')), self.url)
        with self.settings(EVRLIGHT_RELAYS=[]):
            self.assertNotContains(self.client.get(reverse('available_swap_offers')), self.url)

    def test_what_can_be_done_with_it(self):
        self.assertContains(self.client.get(self.url), 'Agree and swap')
        SharedSwap.objects.update(is_open=False)
        self.assertContains(self.client.get(self.url), 'This offer has ended')
        SharedSwap.objects.update(is_open=True, network_mode='mainnet')
        set_site_network('mainnet')
        page = self.client.get(self.url)
        self.assertContains(page, 'This is a swap with real coins')
        self.assertContains(page, 'Agree and swap')
        with self.settings(MAINNET_BROADCAST_ENABLED=False):
            page = self.client.get(self.url)
        self.assertContains(page, 'You can only look at this one here')
        self.assertNotContains(page, 'Agree and swap')
        set_site_network('testnet')
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_trades_on_both_sides_are_in_my_swaps(self):
        SharedSwapTrade.objects.create(
            user=self.ben, site=self.site, offer_id='1', network_mode='testnet', item='ART#One', want='EVR',
            price=Decimal('12.5'), seller_address=ADDRESS, address=BUYER, status='completed', txid=TXID,
        )
        self.assertContains(self.client.get(reverse('my_swap_history')), TXID)
        offer = self.offer(status='settling')
        complete_swap_settlement(offer.pk, TXID)
        self.client.force_login(self.ann)
        self.assertContains(self.client.get(reverse('my_swap_history')), 'Someone on another DeFi Tome site')

    def test_only_a_transaction_that_brought_the_item_counts(self):
        trade = SharedSwapTrade.objects.create(
            user=self.ben, site=self.site, offer_id='1', network_mode='testnet', item='ART#One', want='EVR',
            price=Decimal('12.5'), seller_address=ADDRESS, address=BUYER,
        )
        self.node.on_getrawtransaction = lambda txid: 'raw'
        with patch('DeFi.shared_swaps.lookup_transaction', return_value=shared_swaps.TRANSACTION_FOUND):
            self.node.swap = {'vout': [asset(ADDRESS, 'ART#One', 1)]}
            self.assertFalse(shared_swaps._read_answer(self.site, {'take': '1', 'txid': TXID}))
            shared_swaps._read_answer('00' * 32, {'take': '1', 'error': 'from someone else'})
            trade.refresh_from_db()
            self.assertEqual(trade.status, 'asked')
            self.node.swap = {'vout': [asset(BUYER, 'ART#One', 1)]}
            self.assertTrue(shared_swaps._read_answer(self.site, {'take': '1', 'txid': TXID}))
        trade.refresh_from_db()
        self.assertEqual((trade.status, trade.txid), ('completed', TXID))

    def test_a_refused_swap_that_went_through_after_all(self):
        trade = SharedSwapTrade.objects.create(
            user=self.ben, site=self.site, offer_id='1', network_mode='testnet', item='ART#One', want='EVR',
            price=Decimal('12.5'), seller_address=ADDRESS, address=BUYER,
        )
        shared_swaps._read_answer(self.site, {'take': '1', 'error': 'No.'})
        with patch.object(shared_swaps, '_holds', return_value=False) as holds:
            shared_swaps._follow_trades(timezone.now())
            trade.refresh_from_db()
            self.assertEqual(trade.status, 'failed')
            holds.return_value = True
            cache.clear()
            shared_swaps._follow_trades(timezone.now())
        trade.refresh_from_db()
        self.assertEqual((trade.status, trade.error), ('completed', ''))
