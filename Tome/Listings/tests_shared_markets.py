"""Markets between copies of the site: what is told and believed, and what gets signed."""
import json
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from DeFi import shared_swaps
from DeFi.shared_swaps import NodeAway, SharedSwapError
from DeFi.tests_shared_swaps import FakeNode
from Lightning import nostr
from Lightning.relays import Exchange
from Settings.networks import set_site_network
from Tome.rpc_client import using_network_mode
from Wallet.rpc import BroadcastUncertain, InsufficientSpendableBalance, TransactionRejected, signed_transaction_id

from . import shared_markets
from .fills import sync_order_balance_lock
from .models import (
    BalanceLock,
    LimitOrder,
    MarketFillSettlement,
    MarketOrder,
    OrderExecution,
    SharedMarket,
    SharedMarketTrade,
    SharedOrder,
    StopLossOrder,
    TradingPair,
)
from .views import _next_triggered_stop_loss

ADDRESS, OTHER = 'mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8', 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn'
FIRST, SECOND, THIRD = (f'{digit * 8}-1111-4111-8111-111111111111' for digit in '123')
RAW = 'aa' * 12
SIGNED_ID = signed_transaction_id(RAW + 'ff')
PAST = 'cd' * 32


def pays(address, coin, amount, value=0, kind=None):
    """An output, as the node describes it."""
    script = {'type': kind or ('pubkeyhash' if coin == 'EVR' else 'transfer_asset'), 'addresses': [address]}
    if coin == 'EVR':
        value = amount
    else:
        script['asset'] = {'name': coin, 'amount': amount}
    return {'value': value, 'scriptPubKey': {**script, 'hex': f'{address} {coin} {amount}'}}


def spending(names, outputs, **changes):
    return {
        'vin': [{'txid': name, 'vout': 0, 'sequence': 0xffffffff} for name in names], 'vout': outputs, 'locktime': 0,
        **changes,
    }


class MarketNode(FakeNode):
    def __init__(self):
        super().__init__()
        self.balances = {ADDRESS: {'GOLD': 10, 'SILVER': 50, 'EVR': 100}, OTHER: {'GOLD': 10, 'SILVER': 50, 'EVR': 100}}
        self.assets = {'GOLD': {'name': 'GOLD', 'units': 2}, 'SILVER': {'name': 'SILVER', 'units': 2}}
        self.network = {}  # transactions that arrived
        self.pending, self.mined = {}, {}
        self.texts = []

    def on_getaddressbalance(self, address):
        address = address['addresses'][0] if isinstance(address, dict) else address
        return {'balance': int(Decimal(str(self.balances.get(address, {}).get('EVR', 0))) * 10 ** 8)}

    def on_signmessagewithprivkey(self, key, text):
        self.texts.append(text)
        return f"{key.removeprefix('key of ')} signed {hash(text)}"

    def on_getrawtransaction(self, txid, verbose=False):
        if txid not in self.network:
            raise ValueError('No such mempool or blockchain transaction')
        return {'txid': txid, **self.network[txid]} if verbose else txid

    def on_getaddressmempool(self, query):
        return [{'txid': txid} for txid in self.pending.get(query['addresses'][0], [])]

    def on_getaddresstxids(self, query):
        return self.mined.get(query['addresses'][0], [])


@override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
class SharedMarketCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.node = MarketNode()
        self.key = nostr.new_key()
        self.site = nostr.public_key(self.key)
        self.ann = User.objects.create_user('ann', password='x')
        self.ben = User.objects.create_user('ben', password='x')
        self.addresses = {self.ann.pk: ADDRESS, self.ben.pk: OTHER}
        self.sent = []
        self.relay_takes = True
        for target, fake in {
            'DeFi.shared_swaps.RPC': self.node, 'Wallet.rpc.RPC': self.node, 'Listings.views.RPC': self.node,
            'Listings.views._get_user_primary_address': lambda user: self.addresses.get(user.pk),
            'Listings.views._derive_user_wif_for_address': self.key_of,
            'Wallet.asset_units.rpc_client.get_asset_data': lambda name: self.node.assets.get(name),
            'Lightning.relays.exchange': self.exchange,
        }.items():
            self.enterContext(patch(target, fake))
        self.submit = self.enterContext(patch.object(shared_markets, 'submit_signed_transaction', return_value=PAST))

    def key_of(self, user, address):
        self.assertEqual(address, self.addresses[user.pk])
        return f'key of {address}'

    def exchange(self, events, _filters):
        self.sent += events
        return Exchange(accepted={event['id'] for event in events} if self.relay_takes else set())

    def refused(self, text=''):
        return self.assertRaisesMessage(SharedSwapError, text)

    def pair(self, base='GOLD', quote='EVR', **changes):
        return TradingPair.objects.create(**{'base_token': base, 'quote_token': quote, 'network_mode': 'testnet', **changes})

    def order(self, pair, side='sell', price='2.5', quantity='10', user=None, **changes):
        order = LimitOrder.objects.create(**{
            'user': user or self.ann, 'trading_pair': pair, 'side': side, 'price': Decimal(price),
            'quantity': Decimal(quantity), **changes,
        })
        sync_order_balance_lock(order)
        return order

    # ---------- A note from another copy ----------

    def row(self, order_id=FIRST, side='sell', price='2.5', quantity='4', address=ADDRESS, proof=None):
        return [order_id, side, price, quantity, address, proof]

    def event(self, *orders, age=0, key=None, signed_for=None, tag=None, **changes):
        note = {'v': 1, 'network': 'testnet', 'base': 'GOLD', 'quote': 'EVR', 'orders': list(orders), 'last': None, **changes}
        for order in orders:
            if order[5] is None:
                order[5] = f'{order[4]} signed ' + str(hash(shared_markets._statement(
                    signed_for or self.site, note['network'], note['base'], note['quote'], order,
                )))
        return self.raw_event(
            json.dumps(note), tag or shared_markets._tag(note['network'], note['base'], note['quote']), age, key,
        )

    def raw_event(self, content, tag, age=0, key=None):
        return nostr.make_event(
            key or self.key, shared_swaps.KIND_SWAP, content, [['d', tag], ['t', shared_markets.TOPIC]],
            time.time() - age,
        )

    def shown(self):
        return sorted(shared_markets.current_orders('testnet').values_list('order_id', flat=True))


class NoteTests(SharedMarketCase):
    def test_nonsense_never_reaches_the_node(self):
        good = [FIRST, 'sell', '2.5', '4', ADDRESS, 'proof']
        for changes in (
            {'v': 2}, {'extra': 1}, {'network': 'regtest'}, {'network': []}, {'base': 'EVR', 'quote': 'GOLD'},
            {'base': 'EVR'}, {'quote': 'GOLD'}, {'base': 5}, {'quote': None}, {'base': 'gold'}, {'base': 'GO<b>'},
            {'base': '$GOLD'}, {'base': 'GOLD!'}, {'orders': None}, {'orders': {}},
            {'orders': [good] * 2}, {'orders': [good[:5]]}, {'orders': [[*good[:5], 7]]}, {'orders': ['sell']},
            {'orders': [[str(uuid.uuid4()), *good[1:]] for _ in range(81)]},
            {'last': []}, {'last': ['x', '1', '1']}, {'last': [PAST, '0', '1']}, {'last': [PAST, 1, 1]},
            *({'orders': [[*good[:place], value, *good[place + 1:]]]} for place, value in (
                (0, '1'), (0, FIRST.replace('-', '')), (0, 'A' + FIRST[1:]), (1, 'give'), (2, '0'), (2, '-1'),
                (2, '1e3'), (2, 'NaN'), (2, '0.123456789'), (2, '99999999999'), (3, '0.0'), (3, ' 1'), (3, '1\n'),
                (4, '<script>'), (4, ''), (5, 'x' * 121),
            )),
            {'orders': [[FIRST, 'sell', '200000', '200000', ADDRESS, 'proof']]},
        ):
            with self.subTest(changes), self.refused():
                shared_markets.parse_note(self.event(**changes)['content'])
        for text in ('', '[]', 'null', '[' * 40_000, '{"v":1}',
            '{"v":1,"network":"testnet","base":"\\ud800","quote":"EVR","orders":[],"last":null}', 'x' * 48_001, '9' * 5000):
            with self.subTest(text[:9]), self.refused():
                shared_markets.parse_note(text)
        shared_markets.remember([self.event(base='EVR'), self.event(orders=[good] * 2, key=nostr.new_key())])
        self.assertEqual(self.node.asked, [])
        self.assertFalse(SharedMarket.objects.exists())
        self.assertEqual(shared_markets.parse_note(self.event(orders=[good])['content'])['orders'], [good])

    def test_a_true_note_is_shown_until_the_market_closes(self):
        shared_markets.remember([self.event(self.row(), self.row(SECOND, 'buy', '2'), age=90)])
        self.assertEqual(self.shown(), [FIRST, SECOND])
        market, = shared_markets.markets('testnet')
        self.assertEqual(
            (market.base_token, market.quote_token, market.sell_count, market.buy_count, market.best_sell, market.best_buy),
            ('GOLD', 'EVR', 1, 1, Decimal('2.5'), 2),
        )
        self.assertFalse(shared_markets.current_orders('mainnet').exists())
        self.assertEqual(shared_markets.markets('mainnet'), [])
        with self.settings(EVRLIGHT_RELAYS=[]):
            self.assertEqual((self.shown(), shared_markets.markets('testnet')), ([], []))
        tag = shared_markets._tag('testnet', 'GOLD', 'EVR')
        ended = '{"v":1,"ended":true}'
        shared_markets.remember([self.raw_event(ended, tag, key=nostr.new_key())])  # not its market
        shared_markets.remember([self.raw_event(ended, 'other')])
        self.assertEqual(self.shown(), [FIRST, SECOND])
        shared_markets.remember([self.raw_event(ended, tag, age=30)])
        self.assertEqual((self.shown(), shared_markets.markets('testnet')), ([], []))
        shared_markets.remember([self.event(self.row(), age=60)])  # older than the end
        self.assertEqual(self.shown(), [])
        shared_markets.remember([self.event(self.row())])
        self.assertEqual(self.shown(), [FIRST])

    def test_the_newest_note_counts(self):
        newest, older = self.event(self.row(SECOND), age=10), self.event(self.row(), age=50)
        shared_markets.remember([newest, older])
        self.assertEqual(self.shown(), [SECOND])
        cache.clear()
        shared_markets.remember([older])
        self.assertEqual(self.shown(), [SECOND])

    def test_a_market_that_goes_quiet_disappears(self):
        shared_markets.remember([self.event(self.row(), age=14 * 60)])
        self.assertEqual(self.shown(), [FIRST])
        for table in (SharedMarket, SharedOrder):
            table.objects.update(seen_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual((self.shown(), shared_markets.markets('testnet')), ([], []))
        for table in (SharedMarket, SharedOrder):
            table.objects.update(seen_at=timezone.now() - timedelta(days=2))
        shared_markets.remember([])
        self.assertFalse(SharedMarket.objects.exists() or SharedOrder.objects.exists())

    def test_false_orders(self):
        elsewhere = nostr.public_key(nostr.new_key())
        self.node.balances['mjnoGoLd' + 'x' * 26] = {}
        for name, event in {
            'address without the coins': self.event(self.row(address='mjnoGoLd' + 'x' * 26)),
            'not enough on it': self.event(self.row(quantity='10.01')),
            'not enough to pay with': self.event(self.row(side='buy', price='10.01', quantity='10')),
            'forged': self.event(self.row(proof='nothing')),
            'copied from another site': self.event(self.row(), signed_for=elsewhere),
            'signed for another market': self.event(self.row(proof=self.event_proof(self.row(), quote='SILVER'))),
            'signed with another price': self.event(self.row(proof=self.event_proof(self.row(price='3')))),
            'too many decimals to sell': self.event(self.row(quantity='1.125')),
            'too many decimals to pay': self.event(self.row(price='1.125'), quote='SILVER'),
        }.items():
            with self.subTest(name):
                cache.clear()
                SharedMarket.objects.all().delete()
                shared_markets.remember([event])
                self.assertEqual(self.shown(), [])
        for name, event in {
            'wrong tag': self.event(self.row(), tag=shared_markets._tag('testnet', 'GOLD', 'SILVER')),
            'other network': self.event(self.row(), network='mainnet'),
            'unknown coin': self.event(self.row(), base='LEAD'),
            'unknown coin to pay with': self.event(self.row(), quote='LEAD'),
            'from the future': self.event(self.row(), age=-3600),
            'own': self.event(self.row(), key=shared_swaps.site_key(), signed_for=shared_swaps._site()),
        }.items():
            with self.subTest(name):
                cache.clear()
                SharedMarket.objects.all().delete()
                shared_markets.remember([event])
                self.assertFalse(SharedMarket.objects.exists())

    def event_proof(self, row, **changes):
        return json.loads(self.event(row, **changes)['content'])['orders'][0][5]

    def test_orders_that_together_promise_too_much(self):
        shared_markets.remember([self.event(
            self.row(FIRST, quantity='6'), self.row(SECOND, quantity='5'), self.row(THIRD, quantity='4'),
        )])
        self.assertEqual(self.shown(), [FIRST, THIRD])
        self.node.balances[ADDRESS]['EVR'] = 24
        shared_markets.remember([self.event(
            self.row(FIRST, 'buy', '2.5', '6'), self.row(SECOND, 'buy', '2.5', '4'), self.row(THIRD, 'buy', '1', '9'),
            age=-5,
        )])
        self.assertEqual(self.shown(), [FIRST, THIRD])

    def test_only_changed_terms_are_verified_again(self):
        def checks(**changes):
            self.node.asked.clear()
            shared_markets.remember([self.event(self.row(**changes), age=checks.age)])
            checks.age -= 5
            return self.node.asked.count('verifymessage')
        checks.age = 60
        self.assertEqual(checks(), 1)
        self.assertEqual(checks(quantity='3', proof='not looked at'), 0)
        self.assertEqual(SharedOrder.objects.get().quantity, 3)
        self.assertEqual(checks(price='2.50'), 0)
        for changes in ({'price': '3'}, {'side': 'buy'}, {'address': OTHER}):
            with self.subTest(changes):
                self.assertEqual(checks(**changes), 1)
        self.assertEqual(checks(address=OTHER, price='9', proof='forged'), 1)
        self.assertEqual(self.shown(), [])
        # The coins are looked at every time.
        checks()
        self.node.balances[ADDRESS]['GOLD'] = 3
        checks()
        self.assertEqual(self.shown(), [])

    def test_a_silent_node_is_left_alone_and_the_note_read_later(self):
        self.node.is_away = True
        events = [self.event(self.row()), self.event(key=nostr.new_key())]
        shared_markets.remember(events)
        self.assertEqual(len(self.node.asked), 1)
        self.node.is_away = False
        cache.delete('shared-swaps-rest-testnet')
        shared_markets.remember(events)
        self.assertEqual(self.shown(), [FIRST])

    def test_limits_for_one_site_and_one_round(self):
        with patch.object(shared_markets, 'MAX_MARKETS_FROM_ONE_SITE', 1):
            shared_markets.remember([self.event(self.row()), self.event(quote='SILVER')])
        self.assertEqual(SharedMarket.objects.count(), 1)
        SharedMarket.objects.all().delete()
        SharedOrder.objects.all().delete()
        cache.clear()
        with patch.object(shared_markets, 'MAX_NEW_CHECKS', 1):
            events = [self.event(self.row()), self.event(self.row(SECOND), quote='SILVER')]
            shared_markets.remember(events)
            self.assertEqual(self.shown(), [FIRST])
            shared_markets.remember(events)
        self.assertEqual(self.shown(), [FIRST, SECOND])

    def last_of(self, transaction_, age=0, last=(PAST, '2.5', '4'), quote='EVR'):
        cache.clear()
        self.node.network = {PAST: transaction_} if transaction_ else {}
        shared_markets.remember([self.event(age=age, last=list(last), quote=quote)])
        return SharedMarket.objects.get(quote_token=quote)

    def test_the_last_price_needs_a_genuine_trade(self):
        got, paid = pays(OTHER, 'GOLD', 4), pays(ADDRESS, 'EVR', 10)
        for age, (name, found) in enumerate({
            'not on the network': None, 'no payment': spending([], [got]),
            'another price': spending([], [got, pays(ADDRESS, 'EVR', 9)]),
            'another quantity': spending([], [pays(OTHER, 'GOLD', 5), paid]),
            'another coin': spending([], [pays(OTHER, 'SILVER', 4), paid]),
            'to oneself': spending([], [got, pays(OTHER, 'EVR', 10)]),
        }.items()):
            with self.subTest(name):
                self.assertIsNone(self.last_of(found, age=60 - age).last_price)
        mined = int(time.time()) - 600
        market = self.last_of(spending([], [got, paid], blocktime=mined))
        self.assertEqual((market.last_price, market.last_trade_at.timestamp()), (Decimal('2.5'), mined))
        self.assertEqual(shared_markets.markets('testnet')[0].last_price, Decimal('2.5'))
        # What the node confirmed once stays.
        self.assertEqual(self.last_of(None, age=-5).last_price, Decimal('2.5'))
        self.assertEqual(self.last_of(
            spending([], [got, pays(ADDRESS, 'SILVER', 10)], blocktime=mined), quote='SILVER',
        ).last_price, Decimal('2.5'))


class TellingTests(SharedMarketCase):
    def setUp(self):
        super().setUp()
        self.gold = self.pair()

    def told(self, arrive=True):
        events, arrived = shared_markets.own_events()
        if arrive:
            arrived({event['id'] for event in events})
        for event in events:
            self.assertTrue(nostr.verify_event(event))
        return events

    def test_what_a_note_says(self):
        sell, buy = self.order(self.gold, quantity='4'), self.order(self.gold, 'buy', '2', '3')
        self.order(self.gold, status='cancelled')
        OrderExecution.objects.create(
            trading_pair=self.gold, buyer=self.ben, seller=None, price=Decimal('2.4'), quantity=1, tx_hash=PAST,
        )
        OrderExecution.objects.create(trading_pair=self.gold, buyer=self.ben, seller=self.ann, price=9, quantity=1)
        event, = self.told()
        self.assertIn(['d', shared_markets._tag('testnet', 'GOLD', 'EVR')], event['tags'])
        self.assertIn(['t', shared_markets.TOPIC], event['tags'])
        note = shared_markets.parse_note(event['content'])
        sell.refresh_from_db()
        buy.refresh_from_db()
        self.assertEqual([order[:5] for order in note['orders']], [
            [str(sell.share_id), 'sell', '2.5', '4', ADDRESS], [str(buy.share_id), 'buy', '2', '3', ADDRESS],
        ])
        self.assertEqual(note['last'], [PAST, '2.4', '1'])
        for text in (event['content'], *self.node.texts):
            for name in ('ann', 'ben'):
                self.assertNotIn(name, text)
        # And another copy believes it.
        with patch.object(shared_swaps, '_site', return_value=self.site):
            shared_markets.remember([event])
        self.assertEqual(self.shown(), sorted([str(sell.share_id), str(buy.share_id)]))

    def test_when_it_is_repeated(self):
        self.order(self.gold)
        first, = self.told(arrive=False)
        again, = self.told()  # no relay took the first one
        self.assertEqual(self.told(), [])
        LimitOrder.objects.update(quantity=5)
        changed, = self.told()
        self.assertGreater(changed['created_at'], again['created_at'])  # or a relay may keep the older one
        name = str(LimitOrder.objects.get().share_id)
        for event in (first, again, changed):
            self.assertEqual(json.loads(event['content'])['orders'][0][0], name)
        self.assertEqual(self.told(), [])
        with patch('django.core.cache.backends.locmem.time.time', return_value=time.time() + 301):
            self.assertEqual(len(self.told()), 1)
        self.assertEqual(shared_swaps.PUBLISH_AGAIN, timedelta(minutes=5))

    def test_a_paused_market_is_closed_once(self):
        self.order(self.gold)
        self.gold.is_active = False
        self.gold.save()
        self.assertEqual(self.told(), [])  # nobody knew it
        TradingPair.objects.update(is_active=True)
        shown, = self.told()
        TradingPair.objects.update(is_active=False)
        closed, = self.told()
        self.assertEqual(json.loads(closed['content']), {'v': 1, 'ended': True})
        self.assertEqual(shown['tags'], closed['tags'])
        self.assertGreater(closed['created_at'], shown['created_at'])

    def test_a_market_that_has_closed_stays_quiet_and_can_open_again(self):
        """BUG at the time of writing: own_events fails in every round for 15 minutes after a market has closed.

        The note about the end leaves None in the cache as the time it was shown, and None + 2 is a TypeError. It
        comes out of shared_swaps.exchange(), so the swaps stand still too.
        """
        self.told()
        TradingPair.objects.update(is_active=False)
        self.told()
        self.assertEqual(self.told(), [])
        TradingPair.objects.update(is_active=True)
        self.assertEqual(len(self.told()), 1)

    def test_sending_switched_off(self):
        self.told()
        with self.settings(CHAIN_BROADCAST_PAUSED=True):  # nobody could fill its orders
            self.assertEqual([json.loads(event['content']) for event in self.told()], [{'v': 1, 'ended': True}])

    def orders_told(self):
        event, = self.told()
        return [order[1:4] for order in json.loads(event['content'])['orders']]

    def test_what_can_not_be_had_is_not_offered(self):
        self.order(self.gold, price='1', held_quantity=4, filled_quantity=3, status='partial')
        self.order(self.gold, price='2', quantity='5', held_quantity=5)
        self.assertEqual(self.orders_told(), [['sell', '1', '3']])
        self.order(self.gold, price='3', quantity='8')  # there are only 7 left
        self.order(self.gold, price='4', quantity='7')
        self.assertEqual(self.orders_told(), [['sell', '1', '3'], ['sell', '4', '7']])
        self.addresses.clear()
        LimitOrder.objects.update(price=5)
        self.assertEqual(self.orders_told(), [])

    def test_only_markets_that_others_can_check(self):
        TradingPair.objects.all().delete()
        self.pair('EVR', 'GOLD')
        self.pair('$SHARE', 'EVR')
        self.pair('GOLD', 'SILVER')
        self.assertEqual([json.loads(event['content'])['base'] for event in self.told()], ['GOLD'])

    def test_test_and_real_coins_never_mix(self):
        real = self.pair(network_mode='mainnet')
        self.order(real, price='7')
        self.order(self.gold, price='1')
        self.assertEqual(self.orders_told(), [['sell', '1', '10']])
        set_site_network('mainnet')
        with self.settings(MAINNET_BROADCAST_ENABLED=False):
            self.assertEqual(self.told(), [])
        event, = self.told()
        note = json.loads(event['content'])
        self.assertEqual((note['network'], [order[2] for order in note['orders']]), ('mainnet', ['7']))

    def test_a_silent_node(self):
        self.order(self.gold)
        self.pair('GOLD', 'SILVER')
        self.node.is_away = True
        self.assertEqual(self.told(), [])
        self.assertEqual(len(self.node.asked), 1)
        self.node.is_away = False
        self.assertEqual(self.told(), [])
        cache.clear()
        self.assertEqual(len(self.told()), 2)

    def test_listening(self):
        self.assertFalse(shared_markets.is_listening())
        self.order(self.gold)
        self.assertFalse(shared_markets.is_listening())
        self.told()
        self.assertTrue(shared_markets.is_listening())
        # Someone may still ask for an order that has just ended.
        LimitOrder.objects.update(status='filled')
        self.assertTrue(shared_markets.is_listening())
        LimitOrder.objects.update(updated_at=timezone.now() - timedelta(minutes=16))
        self.assertFalse(shared_markets.is_listening())


KINDS = (('sell', 'EVR'), ('buy', 'EVR'), ('sell', 'SILVER'), ('buy', 'SILVER'))


class MakerCase(SharedMarketCase):
    """A stranger's half of a trade, for an order of ann's."""

    def setUp(self):
        super().setUp()
        for address, name in ((ADDRESS, 'ann'), (OTHER, 'ben')):
            for coin, amount in (('GOLD', 10), ('SILVER', 50), ('EVR', 100)):
                self.node.outputs[f'{name} {coin}', 0] = pays(address, coin, amount)

    def fair(self, side='sell', quote='EVR', quantity=4, price='2.5'):
        """(spent, outputs, gives, gets) of a trade in which both get their change."""
        quantity, total = Decimal(quantity), Decimal(quantity) * Decimal(price)
        gives, gets = shared_markets._gives_and_gets(side, 'GOLD', quote, quantity, total)
        held = {'GOLD': 10, 'SILVER': 50, 'EVR': 100}
        outputs = [
            pays(OTHER, *gives), pays(ADDRESS, *gets), pays(ADDRESS, gives[0], held[gives[0]] - gives[1]),
            pays(OTHER, gets[0], held[gets[0]] - gets[1]),
        ]
        spent = [f'ann {gives[0]}', f'ben {gets[0]}']
        if 'EVR' not in (gives[0], gets[0]):  # for the fee
            spent.append('ben EVR')
            outputs.append(pays(OTHER, 'EVR', Decimal('99.9')))
        return spent, outputs, gives, gets


class CheckingTests(MakerCase):
    def check(self, spent, outputs, gives, gets, **changes):
        self.node.swap = spending(spent, outputs, **changes)
        shared_markets.check_half(RAW, ADDRESS, gives, gets)

    def test_all_kinds_of_trades(self):
        def less(output, by='0.01'):
            script = output['scriptPubKey']
            address, coin = script['addresses'][0], (script.get('asset') or {'name': 'EVR'})['name']
            amount = Decimal(str(script['asset']['amount'] if coin != 'EVR' else output['value']))
            return pays(address, coin, amount - Decimal(by))

        for side, quote in KINDS:
            spent, outputs, gives, gets = self.fair(side, quote)
            other = next(coin for coin in ('GOLD', 'SILVER', 'EVR') if coin not in (gives[0], gets[0]))
            to_ben, to_ann, change, rest = outputs[:4]
            with self.subTest(side=side, quote=quote):
                self.check(spent, outputs, gives, gets)
                self.check(spent, [to_ben, less(to_ann, '-1'), change, rest], gives, gets)  # more than agreed
                self.node.outputs['small', 0] = pays(ADDRESS, *gives)  # the exact amount, without change
                self.check(['small', *spent[1:]], [to_ben, to_ann, rest], gives, gets)
            for name, bad_spent, bad_outputs in (
                ('takes too much', spent, [to_ben, to_ann, less(change), rest]),
                ('keeps the change', spent, [to_ben, to_ann, rest]),
                ('change to someone else', spent, [to_ben, to_ann, pays(OTHER, gives[0], 1), rest]),
                ('pays in tiny pieces', spent, [*outputs, less(to_ann, '1')]),
                ('underpays', spent, [to_ben, less(to_ann), change, rest]),
                ('does not pay', spent, [to_ben, change, rest]),
                ('pays another coin', spent, [to_ben, pays(ADDRESS, other, 1000), change, rest]),
                ('takes a second coin of the same', [*spent, 'small'], outputs),
                ('takes another coin', [*spent, f'ann {other}'], outputs),
                ('takes another coin and returns it', [*spent, f'ann {other}'], [*outputs, pays(ADDRESS, other, 100)]),
                ('takes what is bought', [*spent, f'ann {gets[0]}'], outputs),
                ('takes nothing', spent[1:], outputs),
                ('a spent coin', [*spent, 'gone'], outputs),
                ('pays into a script', spent, [to_ben, change, rest, pays(ADDRESS, *gets, kind='scripthash')]),
            ):
                with self.subTest(name, side=side, quote=quote), self.refused():
                    self.check(bad_spent, bad_outputs, gives, gets)

    def test_unusual_coins_of_the_owner(self):
        spent, outputs, gives, gets = self.fair()
        self.node.outputs['ann GOLD', 0] = pays(ADDRESS, 'GOLD', 10, value=3)
        with self.refused('does not match'):  # takes the EVR that lies with it
            self.check(spent, outputs, gives, gets)
        to_ben, _paid, change, rest = outputs
        self.check(spent, [to_ben, pays(ADDRESS, 'EVR', gets[1] + 3), change, rest], gives, gets)
        self.node.outputs['ann GOLD', 0] = pays(ADDRESS, 'GOLD', 10, kind='new_asset')
        self.check(spent, outputs, gives, gets)
        shared = pays(ADDRESS, 'EVR', 1, kind='multisig')
        shared['scriptPubKey']['addresses'].append(OTHER)
        for strange in (shared, pays(ADDRESS, 'EVR', 1, kind='pubkey'), pays(ADDRESS, 'GOLD', 1, kind='nulldata')):
            self.node.outputs['strange', 0] = strange
            with self.subTest(strange), self.refused('not for sale'):
                self.check([*spent, 'strange'], outputs, gives, gets)

    def test_a_trade_that_is_not_final(self):
        fair = self.fair()
        with self.refused('not final'):
            self.check(*fair, locktime=5)
        with self.refused('not final'):
            self.check(*fair, vin=[{'txid': 'ann GOLD', 'vout': 0, 'sequence': 0xfffffffd}])
        with self.refused():  # new coins of a miner
            self.check(*fair, vin=[{'coinbase': '00', 'sequence': 0xffffffff}])
        for raw in (None, 5, '', 'xyz', 'AA', 'a', 'aa' * 20_001):
            with self.subTest(str(raw)[:5]), self.refused('could not be read'):
                shared_markets.check_half(raw, ADDRESS, *fair[2:])

    def test_a_silent_node_is_not_a_spent_coin(self):
        *_, gives, gets = self.fair()
        with patch.object(shared_swaps, '_decode', return_value=spending(['ann GOLD'], [])):
            self.node.is_away = True
            with self.assertRaises(NodeAway):
                shared_markets.check_half(RAW, ADDRESS, gives, gets)


class SettlingTests(MakerCase):
    def setUp(self):
        super().setUp()
        self.gold = self.pair()
        self.mine = self.share(self.order(self.gold))

    def share(self, order):
        order.share_id = uuid.uuid4()
        order.save()
        return order

    def settle(self, order=None, quantity='4', price='2.5'):
        order = order or self.mine
        # Every trade here has the same id. In real life, earlier ones have another.
        MarketFillSettlement.objects.filter(status='settled').update(txid='')
        self.node.swap = spending(*self.fair(order.side, order.trading_pair.quote_token, quantity, price)[:2])
        return shared_markets.settle(str(order.share_id), quantity, RAW)

    def assertNothingHappened(self):
        self.assertFalse(OrderExecution.objects.exists())
        self.assertFalse(MarketFillSettlement.objects.exclude(status=MarketFillSettlement.STATUS_RELEASED).exists())
        self.assertFalse(LimitOrder.objects.exclude(held_quantity=0, filled_quantity=0).exists())

    def test_someone_elsewhere_buys_and_sells(self):
        for order in (self.mine, self.share(self.order(self.gold, 'buy'))):
            with self.subTest(order.side):
                self.assertEqual(self.settle(order), SIGNED_ID)
                self.submit.assert_called_with(RAW + 'ff')
                trade = OrderExecution.objects.latest('pk')
                self.assertEqual((trade.price, trade.quantity, trade.tx_hash), (Decimal('2.5'), 4, SIGNED_ID))
                self.assertEqual(
                    (trade.seller, trade.buyer, trade.seller_order, trade.buyer_order),
                    (self.ann, None, order, None) if order.side == 'sell' else (None, self.ann, None, order),
                )
                order.refresh_from_db()
                self.assertEqual((order.status, order.filled_quantity, order.held_quantity), ('partial', 4, 0))
                lock = BalanceLock.objects.get(limit_order=order)
                self.assertEqual((lock.status, lock.amount), ('locked', 6 if order.side == 'sell' else 15))
        # Nobody here gets a reservation or an order for the stranger.
        self.assertEqual(BalanceLock.objects.count(), 2)
        self.assertFalse(MarketOrder.objects.exists())
        self.assertEqual(self.settle(quantity='6'), SIGNED_ID)
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.status, self.mine.filled_quantity), ('filled', 10))
        self.assertEqual(BalanceLock.objects.get(limit_order=self.mine).status, 'consumed')
        with self.refused('This order has ended'):
            self.settle(quantity='0.01')

    def test_a_market_for_another_coin(self):
        silver = self.pair('GOLD', 'SILVER')
        for side in ('sell', 'buy'):
            LimitOrder.objects.update(status='cancelled')
            BalanceLock.objects.update(status='released')
            with self.subTest(side):
                self.assertEqual(self.settle(self.share(self.order(silver, side))), SIGNED_ID)

    def test_a_stranger_can_not_set_off_stop_loss_orders(self):
        """They can pick an order far from the market, for next to nothing."""
        stop = StopLossOrder.objects.create(
            user=self.ben, trading_pair=self.gold, side='sell', trigger_price=Decimal('5'), quantity=1,
        )
        self.assertEqual(self.settle(), SIGNED_ID)
        self.assertIsNone(_next_triggered_stop_loss(self.gold, set()))
        OrderExecution.objects.update(buyer=self.ben)
        self.assertEqual(_next_triggered_stop_loss(self.gold, set()), stop)

    def test_the_same_transaction_twice(self):
        self.settle()
        self.node.swap = spending(*self.fair()[:2])
        with self.refused('This order has ended'):
            shared_markets.settle(str(self.mine.share_id), '4', RAW)
        self.assertEqual(OrderExecution.objects.count(), 1)

    def test_a_trade_that_never_arrived(self):
        """It is sent again while it can still happen, and given up when it can't."""
        self.submit.side_effect = BroadcastUncertain('connection dropped')
        self.settle()
        held = MarketFillSettlement.objects.get()
        shared_markets._clear_up(held)
        self.assertEqual(self.submit.call_count, 2)
        self.assertEqual(MarketFillSettlement.objects.get().status, 'uncertain')
        with patch.object(shared_markets, '_fate', return_value=''):
            shared_markets._clear_up(held)
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.matchable_quantity, self.mine.filled_quantity), (10, 0))
        self.settle()
        self.submit.side_effect = None
        shared_markets._clear_up(MarketFillSettlement.objects.latest('pk'))
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.held_quantity, self.mine.filled_quantity), (0, 4))

    def test_the_same_trade_under_another_id(self):
        self.submit.side_effect = BroadcastUncertain('connection dropped')
        self.settle()
        with patch.object(shared_markets, '_fate', return_value=PAST):
            shared_markets._clear_up(MarketFillSettlement.objects.get())
        self.assertEqual(OrderExecution.objects.get().tx_hash, PAST)

    def test_orders_that_can_not_be_filled(self):
        for name, table, changes in (
            ('cancelled', LimitOrder, {'status': 'cancelled'}), ('filled', LimitOrder, {'status': 'filled'}),
            ('partly filled', LimitOrder, {'filled_quantity': Decimal('6.01'), 'status': 'partial'}),
            ('on hold', LimitOrder, {'held_quantity': 7}), ('paused market', TradingPair, {'is_active': False}),
        ):
            with self.subTest(name), transaction.atomic():
                table.objects.update(**changes)
                with self.refused('This order has ended'):
                    self.settle()
                transaction.set_rollback(True)
        with self.refused('This order has ended'):
            self.settle(quantity='10.01')
        for order_id in (FIRST, '', 'x', str(self.mine.pk), '\ud800' * 32):
            with self.subTest(order_id), self.refused('This order has ended'):
                shared_markets.settle(order_id, '1', RAW)
        for quantity in (None, 4, 4.0, '', '0', '-1', '1e1', 'NaN', 'Infinity', '1.123456789', ['4'], True):
            with self.subTest(quantity=quantity), self.refused('could not be read'):
                shared_markets.settle(str(self.mine.share_id), quantity, RAW)
        self.assertEqual(self.node.asked, [])
        with self.refused('precision'):
            self.settle(quantity='1.125')
        with self.refused('too small'):
            self.settle(self.share(self.order(self.gold, price='0.00000001', quantity='1')), '1', '0.00000001')
        self.assertNotIn('signrawtransaction', self.node.asked)
        self.assertNothingHappened()

    def test_only_a_fair_and_signed_trade_is_sent(self):
        self.node.swap = spending(*self.fair(quantity=5)[:2])  # takes 5 for an order of 4
        with self.refused('does not match'):
            shared_markets.settle(str(self.mine.share_id), '4', RAW)
        self.assertNotIn('signrawtransaction', self.node.asked)
        self.node.is_signed = False
        with self.refused('not signed'):
            self.settle()
        self.node.is_away = True
        with patch.object(shared_markets, 'check_half', side_effect=NodeAway), self.refused('can\'t reach'):
            self.settle()
        self.submit.assert_not_called()
        self.assertNothingHappened()

    def test_sending_switched_off(self):
        with self.settings(CHAIN_BROADCAST_PAUSED=True), self.refused('can\'t send'):
            self.settle()
        set_site_network('mainnet')
        with self.refused('can\'t send'):
            self.settle()
        TradingPair.objects.update(network_mode='mainnet')
        with self.settings(MAINNET_BROADCAST_ENABLED=False), self.refused('can\'t send'):
            self.settle()
        self.assertEqual(self.node.asked, [])
        self.assertEqual(self.settle(), SIGNED_ID)

    def test_a_refused_trade_gives_the_amount_back(self):
        for error in (TransactionRejected('missing inputs'), ValueError('strange')):
            self.submit.side_effect = error
            with self.subTest(error), self.refused('did not accept'):
                self.settle()
            self.assertNothingHappened()
        self.assertEqual(BalanceLock.objects.get().amount, 10)
        self.submit.side_effect = None
        self.assertEqual(self.settle(), SIGNED_ID)

    def test_an_uncertain_trade_stays_on_hold_until_it_is_found(self):
        self.submit.side_effect = BroadcastUncertain('connection dropped')
        with self.assertLogs('Listings.shared_markets', 'WARNING'):
            self.assertEqual(self.settle(), SIGNED_ID)
        held = MarketFillSettlement.objects.get()
        self.assertEqual((held.status, held.txid, held.buyer, held.taker_lock), ('uncertain', SIGNED_ID, None, None))
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.matchable_quantity, self.mine.filled_quantity), (6, 0))
        with self.refused('This order has ended'):
            self.settle(quantity='7')

        def follow(minutes):
            cache.delete(f'shared-market-fill-{held.pk}')
            MarketFillSettlement.objects.update(created_at=timezone.now() - timedelta(minutes=minutes))
            shared_markets.follow_trades(timezone.now())
            self.mine.refresh_from_db()
            return self.mine.filled_quantity
        self.assertEqual(follow(3), 0)
        self.node.network[SIGNED_ID] = {}
        self.assertEqual(follow(1), 0)  # it may still be on its way
        self.assertEqual(follow(3), 4)
        self.assertEqual(follow(3), 4)
        self.assertEqual((self.mine.status, self.mine.held_quantity), ('partial', 0))
        self.assertIsNone(OrderExecution.objects.get().buyer)
        self.assertFalse(MarketOrder.objects.exists())

    def test_uncertain_trades_between_people_here_are_left_to_the_command(self):
        MarketFillSettlement.objects.create(
            trading_pair=self.gold, buyer=self.ben, seller=self.ann, price=1, quantity=1, txid=PAST, status='uncertain',
        )
        MarketFillSettlement.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        self.node.network[PAST] = {}
        shared_markets.follow_trades(timezone.now())
        self.assertFalse(OrderExecution.objects.exists())

    def test_two_requests_for_the_same_amount(self):
        """The second one comes while the first is being sent."""
        def second(_signed):
            self.submit.side_effect = None
            with self.refused('someone else was faster'):
                self.settle(quantity='6.01')
            return SIGNED_ID
        self.submit.side_effect = second
        self.assertEqual(self.settle(), SIGNED_ID)
        # Both got through the first look at the order.
        found = LimitOrder.objects.select_related('trading_pair', 'user').get()
        self.assertEqual(self.settle(quantity='6'), SIGNED_ID)
        with patch.object(LimitOrder.objects, 'select_related') as late:
            late.return_value.get.return_value = found
            with patch('Listings.fills._lock_orders', return_value={self.mine.pk: LimitOrder.objects.get()}):
                with self.refused('someone else was faster'):
                    self.settle(quantity='6')
        self.assertEqual(self.submit.call_count, 2)
        self.assertEqual(sum(OrderExecution.objects.values_list('quantity', flat=True)), 10)

    def test_coins_promised_elsewhere(self):
        other = self.order(self.gold, quantity='7')  # 17 GOLD promised, 10 there
        with self.refused('This order has ended'):
            self.settle()
        self.assertEqual(self.settle(quantity='3'), SIGNED_ID)
        other.status = 'cancelled'
        other.save()
        sync_order_balance_lock(other)
        self.assertEqual(self.settle(), SIGNED_ID)
        # What is promised on the other network is other coins.
        self.order(self.pair(network_mode='mainnet'))
        self.assertEqual(self.settle(quantity='1'), SIGNED_ID)


class BuildingTests(MakerCase):
    """The transactions that Wallet.rpc makes for this."""

    def setUp(self):
        super().setUp()
        self.made = self.enterContext(patch('Wallet.rpc.create_raw_transaction', return_value=RAW))
        self.enterContext(patch('Wallet.rpc._resolve_fee_satoshis', return_value=1000))
        self.enterContext(patch('Wallet.rpc._estimate_signed_tx_size_bytes', return_value=500))
        self.coins = {}  # in satoshis: what is picked from an address, whatever is asked for
        self.enterContext(patch('Wallet.rpc._select_evr_inputs', side_effect=self.pick))
        self.enterContext(patch('Wallet.rpc._select_asset_inputs', return_value=(
            [{'txid': 'ben GOLD', 'vout': 0}], Decimal(10), 0,
        )))

    def pick(self, address, needed, **_options):
        self.assertGreaterEqual(self.coins[address], needed)
        name = f'coin of {address}'
        self.node.outputs[name, 0] = pays(address, 'EVR', Decimal(self.coins[address]) / 10 ** 8)
        return [{'txid': name, 'vout': 0}], self.coins[address]

    def test_selling_to_a_buy_order(self):
        from Wallet.rpc import create_raw_atomic_evr_asset_swap_transaction as build
        price = 10 * 10 ** 8
        for change, rest in ((0, 5000), (100, 5000), (546, 5000), (10 ** 8, 10 ** 8), (100, 1446 + 545), (0, 1000)):
            self.coins = {ADDRESS: price + change, OTHER: rest}
            with self.subTest(change=change, rest=rest):
                build(ADDRESS, OTHER, 'GOLD', Decimal(4), Decimal(10))
                inputs, outputs = self.made.call_args.args
                outputs = [
                    pays(address, 'GOLD', Decimal(str(value['transfer']['GOLD']))) if isinstance(value, dict)
                    else pays(address, 'EVR', Decimal(value)) for output in outputs for address, value in output.items()
                ]
                self.node.swap = spending([item['txid'] for item in inputs], outputs)
                shared_markets.check_half(RAW, ADDRESS, ('EVR', Decimal(10)), ('GOLD', Decimal(4)))
                paid = [int(output['value'] * 10 ** 8) for output in outputs]
                self.assertTrue(all(amount >= 546 for amount in paid if amount))
                self.assertTrue(1000 <= sum(self.coins.values()) - sum(paid) < 1000 + 546)
                # Another copy can see the price.
                self.node.network[PAST] = self.node.swap
                with using_network_mode('testnet'):
                    seen, _at = shared_markets._last_trade({
                        'last': [PAST, '2.5', '4'], 'base': 'GOLD', 'quote': 'EVR',
                    }, timezone.now())
                self.assertEqual(seen, Decimal('2.5'))

    def test_sending_a_coin_back(self):
        from Wallet.rpc import InsufficientFeeBalance, create_raw_return_transaction as build
        mine = {'txid': 'mine', 'vout': 0}
        build(OTHER, [(mine, Decimal(1))])
        self.assertEqual(self.made.call_args.args, ([mine], {OTHER: '0.99999000'}))
        self.coins[OTHER] = 2000  # a coin too small to pay the fee gets help
        build(OTHER, [(mine, Decimal('0.00000600'))])
        self.assertEqual(self.made.call_args.args[1], {OTHER: '0.00001600'})
        self.assertEqual([item['txid'] for item in self.made.call_args.args[0]], ['mine', f'coin of {OTHER}'])
        with patch('Wallet.rpc._resolve_fee_satoshis', side_effect=[1000, 5000]), self.assertRaises(InsufficientFeeBalance):
            build(OTHER, [(mine, Decimal('0.00000600'))])


class TakerCase(SharedMarketCase):
    """ben fills an order of someone on another copy."""

    def setUp(self):
        super().setUp()
        for name in ('evr_asset', 'asset_evr', 'asset_asset'):
            self.enterContext(patch(f'Wallet.rpc.create_raw_atomic_{name}_swap_transaction', return_value={'raw_tx': RAW}))
        self.fees = self.enterContext(patch.object(shared_markets, 'require_evr_with_fees'))

    def shared(self, **changes):
        return SharedOrder.objects.create(**{
            'site': self.site, 'order_id': str(uuid.uuid4()), 'network_mode': 'testnet', 'base_token': 'GOLD',
            'quote_token': 'EVR', 'side': 'sell', 'price': Decimal('2.5'), 'quantity': 10, 'address': ADDRESS,
            'seen_at': timezone.now(), **changes,
        })

    def take(self, order=None, quantity='4'):
        return shared_markets.take(self.ben, order or self.shared(), Decimal(quantity))

    def trade(self, **changes):
        return SharedMarketTrade.objects.create(**{
            'user': self.ben, 'site': self.site, 'order_id': FIRST, 'network_mode': 'testnet', 'base_token': 'GOLD',
            'quote_token': 'EVR', 'side': 'buy', 'price': Decimal('2.5'), 'quantity': 4, 'maker_address': ADDRESS,
            'address': OTHER, 'half': RAW, **changes,
        })

    def status(self, trade):
        trade.refresh_from_db()
        return trade.status


class TakingTests(TakerCase):
    def test_a_signed_half_goes_to_the_other_site(self):
        order = self.shared()
        trade = self.take(order)
        trade.refresh_from_db()
        self.assertEqual(
            (trade.status, trade.side, trade.quantity, trade.total, trade.address, trade.maker_address, trade.half),
            ('asked', 'buy', 4, 10, OTHER, ADDRESS, RAW + 'ff'),
        )
        event, = self.sent
        self.assertEqual((event['kind'], event['tags']), (nostr.KIND_MESSAGE, [['p', self.site]]))
        self.assertNotIn(RAW, event['content'])
        message = json.loads(nostr.decrypt(self.key, event['pubkey'], event['content']))
        self.assertEqual(message, {'v': 1, 'fill': order.order_id, 'quantity': '4', 'tx': RAW + 'ff'})
        self.submit.assert_not_called()
        self.assertTrue(shared_markets.is_listening())

    def test_what_is_built_for_each_kind(self):
        from Wallet import rpc
        for side, quote, builder, expected in (
            ('sell', 'EVR', rpc.create_raw_atomic_asset_evr_swap_transaction, {
                'seller_address': ADDRESS, 'buyer_address': OTHER, 'asset_name': 'GOLD', 'asset_quantity': 4,
                'payment_evr': 10,
            }),
            ('buy', 'EVR', rpc.create_raw_atomic_evr_asset_swap_transaction, {
                'payer_address': ADDRESS, 'seller_address': OTHER, 'asset_name': 'GOLD', 'asset_quantity': 4,
                'payment_evr': 10,
            }),
            ('sell', 'SILVER', rpc.create_raw_atomic_asset_asset_swap_transaction, {
                'seller_address': ADDRESS, 'buyer_address': OTHER, 'seller_asset_name': 'GOLD',
                'seller_asset_quantity': 4, 'buyer_asset_name': 'SILVER', 'buyer_asset_quantity': 10,
            }),
            ('buy', 'SILVER', rpc.create_raw_atomic_asset_asset_swap_transaction, {
                'seller_address': ADDRESS, 'buyer_address': OTHER, 'seller_asset_name': 'SILVER',
                'seller_asset_quantity': 10, 'buyer_asset_name': 'GOLD', 'buyer_asset_quantity': 4,
            }),
        ):
            with self.subTest(side=side, quote=quote):
                SharedMarketTrade.objects.all().delete()
                self.take(self.shared(side=side, quote_token=quote))
                builder.assert_called_with(**expected)
                self.fees.assert_called_with(OTHER, 10 if (side, quote) == ('sell', 'EVR') else 0, transactions=1)

    def test_what_is_refused(self):
        def check(text, order=None, quantity='4'):
            with self.subTest(text), self.refused(text):
                self.take(order, quantity)
        check('Only 10 of this order', quantity='10.01')
        check('greater than zero', quantity='0')
        check('greater than zero', quantity='-1')
        check('precision', quantity='1.125')
        check('too small', self.shared(price=Decimal('0.00000001')))
        check('your own order', self.shared(address=OTHER))
        check('has ended', self.shared(is_open=False))
        check('has ended', self.shared(seen_at=timezone.now() - timedelta(minutes=16)))
        check('on the other network', self.shared(network_mode='mainnet'))
        with using_network_mode('mainnet'):
            check('on the other network')
        with self.settings(CHAIN_BROADCAST_PAUSED=True):
            check('paused')
        with self.settings(EVRLIGHT_RELAYS=[]):
            check('has ended')
        self.node.balances[OTHER] = {'EVR': 9.99, 'GOLD': 3}
        check('don\'t have 10 EVR free')
        check('don\'t have 4 GOLD free', self.shared(side='buy'))
        self.node.balances[OTHER] = {'EVR': 100}
        self.order(self.pair(), 'buy', '10', '9.5', user=self.ben)  # promised to an order here
        check('don\'t have 10 EVR free')
        BalanceLock.objects.all().delete()
        self.fees.side_effect = InsufficientSpendableBalance('no')
        check('need a new block')
        self.fees.side_effect = None
        with patch.object(shared_swaps, '_sign', side_effect=NodeAway):
            check('did not answer')
        with patch.object(shared_swaps, 'MAX_TX_CHARS', 5):
            check('too many small pieces')
        del self.addresses[self.ben.pk]
        check('Create your wallet first')
        self.assertFalse(SharedMarketTrade.objects.exists())
        self.assertEqual(self.sent, [])

    def test_one_at_a_time(self):
        first = self.take()
        with self.refused('still waiting for an answer'):
            self.take()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.trade()
        self.trade(user=self.ann)
        first.delete()
        # Two at the same moment: the database says no.
        with patch.object(shared_markets, '_build', side_effect=lambda *_: (self.trade(), {'raw_tx': RAW})[1]):
            with self.refused('still waiting for an answer'):
                self.take()
        self.assertEqual(SharedMarketTrade.objects.filter(user=self.ben).count(), 1)
        self.assertEqual(len(self.sent), 1)

    def test_a_loose_try_blocks_another_one_for_the_same_order(self):
        order = self.shared()
        for status, blocks in (
            ('failed', True), ('unanswered', True), ('ended', False), ('withdrawn', False), ('completed', False),
        ):
            with self.subTest(status):
                SharedMarketTrade.objects.all().delete()
                self.trade(order_id=order.order_id, status=status)
                if blocks:
                    with self.refused('Withdraw it under My orders first'):
                        self.take(order)
                    self.take()  # another order is fine
                else:
                    self.take(order)

    def test_a_relay_that_can_not_be_reached(self):
        self.relay_takes = False
        with self.refused('could not be reached'):
            self.take()
        self.assertEqual(SharedMarketTrade.objects.get().status, 'unanswered')


class AfterwardsTests(TakerCase):
    """What became of a trade that ben asked for."""

    def setUp(self):
        super().setUp()
        self.half = spending(['maker', 'mine'], [pays(OTHER, 'GOLD', 4), pays(ADDRESS, 'EVR', 10)])
        self.node.swap = self.half
        self.node.outputs = {('maker', 0): pays(ADDRESS, 'GOLD', 4), ('mine', 0): pays(OTHER, 'EVR', 11)}
        self.return_ = self.enterContext(patch('Wallet.rpc.create_raw_return_transaction', return_value=RAW))
        self.enterContext(patch('Wallet.rpc.sign_raw_transaction', return_value=RAW + 'ee'))

    def answer(self, trade, site=None, **changes):
        return shared_markets.read_answer(site or self.site, {
            'v': 1, 'fill': FIRST, 'half': shared_markets.name_of_half(trade.half), **changes,
        })

    def look(self, trade):
        cache.delete(f'shared-market-look-{trade.pk}')
        shared_markets.follow_trades(timezone.now())
        return self.status(trade)

    def test_only_this_very_trade_counts(self):
        trade = self.trade()
        self.assertFalse(self.answer(trade, txid=PAST))  # the node doesn't know it yet
        self.assertFalse(self.answer(trade, txid='nonsense'))
        for name, other in {
            'another trade': spending(['maker', 'mine'], [pays(OTHER, 'GOLD', 3), pays(ADDRESS, 'EVR', 10)]),
            'to someone else': spending(['maker', 'mine'], [pays(ADDRESS, 'GOLD', 4), pays(ADDRESS, 'EVR', 10)]),
            'other coins': spending(['maker', 'yours'], self.half['vout']),
        }.items():
            with self.subTest(name):
                self.node.network[PAST] = other
                self.assertFalse(self.answer(trade, txid=PAST))
                self.assertEqual(self.status(trade), 'asked')
        self.node.network[PAST] = self.half
        self.assertTrue(self.answer(trade, site='00' * 32, txid=PAST))  # from someone else
        self.assertTrue(self.answer(trade, half='00' * 32, error='No.'))  # about an earlier try
        self.assertTrue(self.answer(trade, half=None, txid=PAST))
        self.assertEqual(self.status(trade), 'asked')
        self.assertTrue(self.answer(trade, txid=PAST))
        self.assertEqual((self.status(trade), trade.txid, trade.error), ('completed', PAST, ''))
        self.answer(trade, error='No.')
        self.assertEqual(self.status(trade), 'completed')

    def test_a_node_that_can_not_say(self):
        trade = self.trade()
        self.node.is_away = True
        self.assertFalse(self.answer(trade, txid=PAST))
        self.assertEqual(self.status(trade), 'asked')

    def test_a_refusal_is_cleaned(self):
        trade = self.trade()
        self.answer(trade, error='No\n\x1b[31m\u202e way. ' + 'x' * 500)
        self.assertEqual(self.status(trade), 'failed')
        self.assertTrue(trade.error.startswith('The other site said: No[31m way. xxx'))
        self.assertLessEqual(len(trade.error), 230)
        trade = self.trade()
        self.answer(trade, error=['No'])
        self.assertEqual(self.status(trade), 'asked')

    def test_giving_up_on_a_silent_site(self):
        trade = self.trade()
        self.assertEqual(self.look(trade), 'asked')
        SharedMarketTrade.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(self.look(trade), 'unanswered')
        self.assertIn('did not confirm', trade.error)
        self.node.network[PAST] = self.half
        self.answer(trade, txid=PAST)  # late
        self.assertEqual(self.status(trade), 'completed')

    def test_still_possible_then_ended(self):
        for status in SharedMarketTrade.LOOSE_STATUSES:
            with self.subTest(status):
                trade = self.trade(status=status, error='Why.')
                self.assertEqual(self.look(trade), status)
                coin = self.node.outputs.pop(('maker', 0))
                # Someone else got it, in a transaction that ben has nothing to do with.
                self.node.mined[OTHER] = [PAST]
                self.node.network[PAST] = spending(['maker'], [pays(OTHER, 'GOLD', 4)])
                with patch.object(shared_markets, '_is_gone_for_good', return_value=False):
                    self.assertEqual(self.look(trade), status)  # not in a block, so it can still vanish
                with patch.object(shared_markets, '_is_gone_for_good', return_value=True):
                    self.assertEqual(self.look(trade), 'ended')
                self.assertEqual(
                    trade.error, 'Why. Its coins have moved, so this trade can no longer happen. Nothing was paid.',
                )
                self.node.outputs['maker', 0] = coin

    def test_it_went_through_without_an_answer(self):
        self.node.outputs.clear()
        self.node.network = {PAST: self.half, '11' * 32: spending(['x'], [])}
        for status in (*SharedMarketTrade.LOOSE_STATUSES, 'withdrawn'):
            for place in ('pending', 'mined'):
                with self.subTest(status=status, place=place):
                    self.node.pending, self.node.mined = {}, {}
                    getattr(self.node, place)[OTHER] = ['11' * 32, PAST]
                    trade = self.trade(status=status, error='No.')
                    self.assertEqual(self.look(trade), 'completed')
                    self.assertEqual((trade.txid, trade.error), (PAST, ''))

    def test_looking_is_not_done_all_the_time(self):
        trade = self.trade(status='failed')
        self.node.is_away = True
        shared_markets.follow_trades(timezone.now())
        asked = len(self.node.asked)
        cache.delete(f'shared-market-look-{trade.pk}')
        shared_markets.follow_trades(timezone.now())  # the node is left alone
        cache.set(f'shared-market-look-{trade.pk}', 1, 60)
        self.node.is_away = False
        cache.delete('shared-swaps-rest-testnet')
        shared_markets.follow_trades(timezone.now())  # a minute has to pass
        self.assertEqual((len(self.node.asked), self.status(trade)), (asked, 'failed'))

    def test_withdrawing(self):
        trade = self.trade(status='unanswered', error='Why.')
        shared_markets.withdraw(self.ben, trade)
        self.return_.assert_called_once_with(OTHER, [({'txid': 'mine', 'vout': 0}, 11)])  # only ben's coin
        self.submit.assert_called_once_with(RAW + 'ee')
        self.assertEqual((self.status(trade), trade.error), ('withdrawn', ''))
        self.assertFalse(trade.can_withdraw)
        del self.node.outputs['mine', 0]
        self.assertEqual(self.look(trade), 'withdrawn')

    def test_withdrawing_what_is_over(self):
        trade = self.trade(status='failed')
        self.node.outputs.clear()
        with patch.object(shared_markets, '_is_gone_for_good', return_value=True):
            shared_markets.withdraw(self.ben, trade)
        self.assertEqual(self.status(trade), 'ended')
        trade = self.trade(status='failed')
        self.node.network[PAST], self.node.pending = self.half, {OTHER: [PAST]}
        with self.refused('gone through after all'):
            shared_markets.withdraw(self.ben, trade)
        self.assertEqual(self.status(trade), 'completed')
        self.submit.assert_not_called()

    def test_withdrawing_that_does_not_work(self):
        trade = self.trade(status='failed')
        for text, target, error in (
            ('could not confirm', 'Listings.shared_markets.submit_signed_transaction', BroadcastUncertain('x')),
            ('rejected', 'Listings.shared_markets.submit_signed_transaction', TransactionRejected('rejected')),
            ('did not answer', 'DeFi.shared_swaps._ask', NodeAway('x')),
        ):
            with self.subTest(text), patch(target, side_effect=error), self.refused(text):
                shared_markets.withdraw(self.ben, trade)
        with self.settings(CHAIN_BROADCAST_PAUSED=True), self.refused('paused'):
            shared_markets.withdraw(self.ben, trade)
        self.node.outputs['mine', 0] = pays(OTHER, 'SILVER', 11)
        with self.refused('can\'t be withdrawn'):
            shared_markets.withdraw(self.ben, trade)
        self.assertEqual(self.status(trade), 'failed')


class MessageTests(MakerCase):
    """Requests and answers as they come from the relays."""

    def message(self, age=0, to=None, **content):
        to = to or shared_swaps._site()
        return nostr.make_event(
            self.key, nostr.KIND_MESSAGE, nostr.encrypt(self.key, to, json.dumps({'v': 1, **content})), [['p', to]],
            time.time() - age,
        )

    def read(self, event):
        answer = shared_swaps._read_message(event)
        return answer and json.loads(nostr.decrypt(self.key, answer['pubkey'], answer['content']))

    def test_a_request_for_an_order(self):
        order = self.order(self.pair(), share_id=uuid.UUID(FIRST))
        self.node.swap = spending(*self.fair()[:2])
        request = {'fill': FIRST, 'quantity': '4', 'tx': RAW}
        self.assertIsNone(self.read(self.message(age=200, **request)))
        self.assertIsNone(self.read(self.message(to=nostr.public_key(nostr.new_key()), **request)))
        event = self.message(**request)
        half = shared_markets.name_of_half(RAW)
        self.assertEqual(self.read(event), {'v': 1, 'fill': FIRST, 'half': half, 'txid': SIGNED_ID})
        self.assertIsNone(self.read(event))  # the same one again
        order.refresh_from_db()
        self.assertEqual(order.filled_quantity, 4)
        self.assertEqual(self.read(self.message(fill=FIRST, quantity='9', tx=RAW)), {
            'v': 1, 'fill': FIRST, 'half': half, 'error': 'This order has ended, or someone else was faster.',
        })
        self.assertIn('could not be read', self.read(self.message(fill=FIRST, tx=RAW))['error'])
        with patch.object(shared_markets, 'settle', side_effect=ValueError('secret')):
            with self.assertLogs('DeFi.shared_swaps', 'ERROR'):
                answer = self.read(self.message(**request, again=1))
        self.assertEqual(answer['error'], 'The other site has a problem. Try again later.')

    def test_a_request_for_a_swap_goes_the_other_way(self):
        with patch.object(shared_swaps, 'settle', return_value=PAST) as swap, patch.object(shared_markets, 'settle') as fill:
            self.assertEqual(self.read(self.message(take=FIRST, tx=RAW)), {'v': 1, 'take': FIRST, 'txid': PAST})
        swap.assert_called_once_with(FIRST, RAW)
        fill.assert_not_called()

    def test_answers_of_both_kinds(self):
        for kind, module, reader in (
            ('fill', shared_markets, 'read_answer'), ('take', shared_swaps, '_read_answer'),
        ):
            with self.subTest(kind), patch.object(module, reader, side_effect=[False, NodeAway, True]) as read:
                event = self.message(**{kind: FIRST, 'txid': PAST})
                for _ in range(4):  # looked at again until it is understood
                    self.assertIsNone(shared_swaps._read_message(event))
                self.assertEqual(read.call_count, 3)
                read.assert_called_with(self.site, {'v': 1, kind: FIRST, 'txid': PAST})

    def test_nonsense(self):
        for content in ({'v': 2, 'fill': FIRST, 'tx': RAW}, {'fill': 5, 'tx': RAW}, {'tx': RAW}, {}):
            with self.subTest(content):
                self.assertIsNone(shared_swaps._read_message(self.message(**content)))
        for tx in (None, 5, [], {}, 'xyz'):
            with self.subTest(tx=tx):
                self.assertIn('error', self.read(self.message(fill=FIRST, quantity='1', tx=tx)))

    def test_one_round_of_the_worker(self):
        order = self.order(self.pair(), share_id=uuid.UUID(FIRST))
        self.node.swap = spending(*self.fair()[:2])
        note = self.event(self.row(SECOND, address=OTHER), base='SILVER')
        request = self.message(fill=FIRST, quantity='4', tx=RAW)
        with patch('Lightning.relays.exchange') as relay:
            relay.side_effect = lambda events, filters: Exchange(
                [request, note] if filters else [], {event['id'] for event in events},
            )
            shared_swaps.exchange()
        (told, filters), (answers, _) = (call.args for call in relay.call_args_list)
        self.assertEqual([nostr.KIND_MESSAGE] in [wanted['kinds'] for wanted in filters], True)
        self.assertEqual(json.loads(told[0]['content'])['orders'][0][0], FIRST)
        self.assertEqual(len(answers), 1)
        self.assertEqual(self.shown(), [SECOND])
        order.refresh_from_db()
        self.assertEqual(order.filled_quantity, 4)


class FoundProblemTests(MakerCase):
    """BUGS in the engine at the time of writing. Each test says what should happen."""

    def message(self, **content):
        to = shared_swaps._site()
        return nostr.make_event(
            self.key, nostr.KIND_MESSAGE, nostr.encrypt(self.key, to, json.dumps({'v': 1, **content})), [['p', to]],
        )

    def test_broken_text_from_a_stranger_does_not_stop_the_round(self):
        """BUG: a lone surrogate raises UnicodeEncodeError out of _read_message, and so out of exchange()."""
        for content in (
            {'fill': FIRST, 'quantity': '1', 'tx': '\ud800'},  # name_of_half
            {'fill': '\ud800', 'error': 'x'}, {'take': '\ud800', 'error': 'x'},  # the lookup in the database
        ):
            with self.subTest(content):
                shared_swaps._read_message(self.message(**content))

    def test_one_broken_wallet_does_not_stop_everyone(self):
        """BUG: a key that can't be found counts as a silent node, so nothing of this site is shared for two minutes."""
        gold = self.pair()
        self.order(gold, user=self.ben)
        self.order(self.pair('SILVER', 'EVR'))

        def key_of(user, address):
            if user == self.ben:
                raise ValueError('Address not found in first 200 derived addresses.')
            return f'key of {address}'
        with patch('Listings.views._derive_user_wif_for_address', key_of):
            events, _arrived = shared_markets.own_events()
        self.assertFalse(shared_swaps._is_resting('testnet'))
        self.assertIn('SILVER', [json.loads(event['content'])['base'] for event in events])


class PastPriceTests(SharedMarketCase):
    """Past prices travel in notes of their own and are only for the chart."""

    def setUp(self):
        super().setUp()
        SharedMarket.objects.create(
            site=self.site, network_mode='testnet', base_token='GOLD', quote_token='EVR', seen_at=timezone.now(),
        )

    def note(self, trades, *, age=0, key=None, topic_tag=True, **changes):
        content = {'v': 1, 'network': 'testnet', 'base': 'GOLD', 'quote': 'EVR', 'trades': trades, **changes}
        event = nostr.make_event(
            key or self.key, shared_swaps.KIND_SWAP, json.dumps(content),
            [['d', 'x'], ['t', shared_markets.TRADES_TOPIC]], int(time.time()) - age,
        )
        return event

    def prices(self):
        return shared_markets.past_prices('testnet', 'GOLD', 'EVR')

    def test_told_once_until_there_is_a_new_trade(self):
        pair = self.pair()
        self.assertEqual(shared_markets.own_trade_events()[0], [])
        for price in (1, 2):
            OrderExecution.objects.create(trading_pair=pair, buyer=self.ann, seller=self.ben, price=price, quantity=1)
        events, arrived = shared_markets.own_trade_events()
        note = shared_markets._parse_trades(events[0]['content'])
        self.assertEqual([price for _, price in note['trades']], ['1', '2'])
        self.assertNotIn('ann', events[0]['content'])
        self.assertNotIn(ADDRESS, events[0]['content'])
        arrived(set())
        self.assertEqual(len(shared_markets.own_trade_events()[0]), 1)
        arrived({events[0]['id']})
        self.assertEqual(shared_markets.own_trade_events()[0], [])
        OrderExecution.objects.create(trading_pair=pair, buyer=self.ann, seller=self.ben, price=3, quantity=1)
        later, = shared_markets.own_trade_events()[0]
        self.assertGreater(later['created_at'], events[0]['created_at'])

    def test_kept_for_the_market_of_that_site(self):
        old, new = self.note([[200, '2'], [100, '1.5']], age=60), self.note([[300, '3']])
        shared_markets.remember_trades([old])
        self.assertEqual(self.prices(), [[100, '1.5'], [200, '2']])
        shared_markets.remember_trades([new, old])
        self.assertEqual(self.prices(), [[300, '3']])
        shared_markets.remember_trades([self.note([[400, '4']], key=nostr.new_key())])
        self.assertEqual(self.prices(), [[300, '3']])

    def test_wrong_notes(self):
        far = int(time.time()) + 9999
        for name, event in {
            'text as time': self.note([['100', '1']]), 'future trade': self.note([[far, '1']]),
            'no price': self.note([[100, '0']]), 'number as price': self.note([[100, 1]]),
            'script as price': self.note([[100, '</script>']]), 'nested': self.note([[100, ['1']]]),
            'truth as time': self.note([[True, '1']]), 'not a list': self.note({'a': 1}),
            'coin that is a list': self.note([[100, '1']], base=['GOLD']), 'other network': self.note([[100, '1']], network='mainnet'),
            'too many': self.note([[100, '1']] * 501), 'extra field': self.note([[100, '1']], extra=1),
            'note from the future': self.note([[100, '1']], age=-3600),
        }.items():
            with self.subTest(name):
                shared_markets.remember_trades([event])
                self.assertEqual(self.prices(), [])

    def test_a_site_that_only_tells_its_latest_price(self):
        SharedMarket.objects.update(last_price=Decimal('2.5'), last_trade_at=timezone.now())
        (_, price), = self.prices()
        self.assertEqual(Decimal(price), Decimal('2.5'))

    def test_a_whole_round(self):
        event = self.note([[100, '1']])
        asked = []

        def exchange(_events, filters):
            asked.extend(filters)
            return Exchange(events=[event], answered={'wss://relay.invalid'})
        with patch('Lightning.relays.exchange', exchange):
            shared_swaps.exchange()
            cache.delete('shared-swaps-read')
            shared_swaps.exchange()
            cache.delete('shared-swaps-read')
        self.assertEqual(self.prices(), [[100, '1']])
        first, second = (row for row in asked if row.get('#t') == [shared_markets.TRADES_TOPIC])
        self.assertGreater(second['since'], first['since'])
        with patch.object(shared_swaps, 'remember') as remember, patch('Lightning.relays.exchange', exchange):
            shared_swaps.exchange()
        remember.assert_called_once_with([])
