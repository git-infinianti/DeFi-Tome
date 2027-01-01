"""Pools, lending and savings of other copies: what is believed, and what is signed. No node and no relay.

scripts/practice_scenarios/others.py lets two copies use each other's on a real network.
"""
import json
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from hdwallet.entropies import BIP39Entropy

from DeFi import shared_swaps
from Lightning import nostr
from Wallet.models import UserWallet, WalletAddress

from . import elsewhere
from .actions import Prepared
from .chain import Party, PracticeError
from .models import ChainAction, OutsidePerson, OutsideRequest, SharedItem
from Frontier.house.models import TokenPool

KEY = nostr.new_key()
SITE = nostr.public_key(KEY)
MINE, VAULT, THEIRS = 'mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8', 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn', 'n1ZCYg9YXtB5XCZazLxSmPDa8iwJRZHhGx'
POOL = {
    'kind': 'pool', 'key': '3', 'vault': VAULT, 'proof': 'signed', 'coin_a': 'EVR', 'coin_b': 'APPLES', 'fee': '0.3', 'share': 'SITE/POOL_3',
}
MARKET = {
    'kind': 'market', 'key': '4', 'vault': VAULT, 'proof': 'signed', 'coin': 'APPLES', 'receipt': 'SITE/LEND_4', 'open': True,
    'base_rate': '2', 'optimal_use': '80', 'slope_low': '4', 'slope_high': '75', 'borrow_limit': '60',
    'liquidation_limit': '75', 'liquidation_bonus': '10',
}
PRICE = {
    'kind': 'price', 'key': 'APPLES', 'price': '0.25', 'low': '0.2', 'high': '0.3', 'sources': 1, 'txid': 'ab' * 32,
    'at': int(time.time()), 'end': int(time.time()) + 3600,
}


def note(*items, number=0, at=None, network='testnet', key=KEY):
    return nostr.make_event(
        key, shared_swaps.KIND_SWAP, json.dumps({'v': 1, 'network': network, 'items': list(items)}),
        [['d', f'defi-tome/pools/{network}/{number}'], ['t', elsewhere.TOPIC]], at or time.time(),
    )


class NoteTests(SimpleTestCase):
    def read(self, item):
        return elsewhere.parse_note(json.dumps({'v': 1, 'network': 'testnet', 'items': [item]}))[1]

    def test_reads_what_it_knows(self):
        for item in (POOL, MARKET, PRICE):
            self.assertEqual(self.read({**item, 'from a newer version': 1}), [item])

    def test_leaves_out_what_makes_no_sense(self):
        for item, changes in (
            (POOL, (
                {'coin_b': 'EVR'}, {'coin_b': 'apples'}, {'coin_b': 'A#B'}, {'fee': '-1'}, {'fee': '0.333'}, {'fee': 1},
                {'fee': 'NaN'}, {'vault': '<b>'}, {'key': 'x'}, {'key': 3}, {'share': None}, {'kind': 'cat'}, {'kind': []},
            )),
            (MARKET, ({'optimal_use': '100'}, {'optimal_use': '0'}, {'liquidation_limit': '101'}, {'open': 'yes'}, {'receipt': ''})),
            (PRICE, ({'price': '0'}, {'price': '1e5'}, {'txid': 'x'}, {'end': '5'}, {'end': 10 ** 15}, {'sources': True})),
        ):
            for change in changes:
                self.assertEqual(self.read({**item, **change}), [], change)

    def test_a_note_with_a_wrong_form(self):
        for text in ('', '[', '[]', '{}', '{"v":2,"network":"testnet","items":[]}', '{"v":1,"network":"moon","items":[]}',
                     '{"v":1,"network":"testnet","items":5}', '"' + 'x' * 50_000 + '"'):
            self.assertIsNone(elsewhere.parse_note(text))

    def test_items_are_spread_over_notes(self):
        items = [{'kind': 'pool', 'key': str(number), 'x': 'x' * 900} for number in range(50)]
        notes = elsewhere._notes(items)
        self.assertEqual([item for part in notes for item in part], items)
        self.assertTrue(all(len(json.dumps(part)) < 23_000 for part in notes))


@override_settings(EVRLIGHT_RELAYS=['http://127.0.0.1:1/relay/'])
class SharedTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user('ann')
        self.is_genuine = True
        node = self.enterContext(patch.object(elsewhere, 'RPC'))
        node.verifymessage.side_effect = lambda *_args: self.is_genuine
        self.answers = {'getassetdata': lambda name: {'name': name}, 'getblockcount': lambda: 1}
        self.enterContext(patch.object(shared_swaps, '_ask', side_effect=lambda method, *args: self.answers[method](*args)))

    def item(self, data=POOL, **changes):
        return SharedItem.objects.create(
            site=SITE, network_mode='testnet', kind=data['kind'], key=data['key'], note=0, data={**data, **changes},
            seen_at=timezone.now(),
        )


class RememberTests(SharedTestCase):
    def kept(self):
        return [(item.kind, item.key) for item in SharedItem.objects.all()]

    def test_shows_what_is_in_the_newest_note(self):
        now = int(time.time())
        elsewhere.remember([note(POOL, MARKET, at=now - 5)])
        first = SharedItem.objects.get(kind='pool')
        self.assertEqual(self.kept(), [('pool', '3'), ('market', '4')])
        elsewhere.remember([note({**POOL, 'fee': '1'}, at=now), note(POOL, MARKET, at=now - 5)])
        self.assertEqual(self.kept(), [('pool', '3')])
        self.assertEqual((SharedItem.objects.get().pk, SharedItem.objects.get().data['fee']), (first.pk, '1'))
        elsewhere.remember([note(POOL, MARKET, at=now - 5)])  # the old one comes by again
        self.assertEqual(self.kept(), [('pool', '3')])

    def test_other_notes_of_that_site_stay(self):
        elsewhere.remember([note(POOL), note(MARKET, number=1)])
        elsewhere.remember([note(number=1, at=time.time() + 2)])
        self.assertEqual(self.kept(), [('pool', '3')])

    def test_not_what_the_node_denies(self):
        self.is_genuine = False
        elsewhere.remember([note(POOL, PRICE)])
        self.assertEqual(self.kept(), [('price', 'APPLES')])

    def test_not_a_coin_that_does_not_exist(self):
        self.answers['getassetdata'] = lambda name: None
        elsewhere.remember([note(POOL)])
        self.assertEqual(self.kept(), [])

    def test_waits_for_a_node_that_is_away(self):
        def away(*_args):
            raise shared_swaps.NodeAway('off')
        self.answers['getassetdata'] = away
        with patch.object(shared_swaps, '_rest') as rest:
            elsewhere.remember([note(POOL)])
        rest.assert_called_once()
        self.assertEqual(self.kept(), [])

    def test_not_its_own_nor_the_other_network_nor_the_future(self):
        with patch.object(shared_swaps, '_site', return_value=SITE):
            elsewhere.remember([note(POOL)])
        elsewhere.remember([note(POOL, network='mainnet'), note(POOL, at=time.time() + 5000)])
        self.assertEqual(self.kept(), [])

    def test_limits(self):
        with patch.object(elsewhere, 'MAX_FROM_ONE_SITE', 1), patch.object(elsewhere, 'MAX_SITES', 1):
            elsewhere.remember([note(POOL, MARKET), note(POOL, key=nostr.new_key())])
        self.assertEqual(self.kept(), [('pool', '3')])


class PageTests(SharedTestCase):
    def test_a_site_that_went_quiet_is_not_shown(self):
        self.item()
        self.assertEqual([pool.share_asset for pool in elsewhere.pools()], ['SITE/POOL_3'])
        SharedItem.objects.update(seen_at=timezone.now() - timedelta(minutes=20))
        self.assertEqual(elsewhere.pools(), [])
        self.assertFalse(elsewhere.exists())

    def test_sharing_that_is_off_shows_nothing(self):
        self.item()
        with self.settings(EVRLIGHT_RELAYS=[]):
            self.assertEqual(elsewhere.pools(), [])

    def test_the_pages_show_them_without_anything_here(self):
        for data in (POOL, MARKET, PRICE):
            self.item(data)
        self.client.force_login(self.user)
        with (
            patch('Frontier.house.pools.balance', return_value=Decimal(100)), patch('Frontier.house.pools.outstanding', return_value=Decimal(50)),
            patch('Frontier.house.lending.balance', return_value=Decimal(100)), patch('Frontier.house.lending.outstanding', return_value=Decimal(50)),
            patch('Practice.chain.coin_data', side_effect=lambda coin: {'name': coin, 'units': 2}),
            patch('Practice.page.held_coins', return_value=[]), patch('Frontier.house.prices.live_pool_price', return_value=None),
        ):
            for name in ('liquidity', 'lending_home', 'price_feeds'):
                response = self.client.get(reverse(name))
                self.assertContains(response, 'On another DeFi Tome site', msg_prefix=name)

    def test_refs(self):
        item = self.item()
        self.assertEqual(elsewhere.find('pool', item.ref, 'gone'), item)
        for ref in ('x', 'x0', f'{item.pk}', 'x1 or 1', None):
            with self.assertRaisesMessage(PracticeError, 'gone'):
                elsewhere.find('pool', ref, 'gone')
        with self.assertRaisesMessage(PracticeError, 'gone'):
            elsewhere.find('market', item.ref, 'gone')


def pays(address, amount):
    return {'value': str(amount), 'scriptPubKey': {'type': 'pubkeyhash', 'addresses': [address]}}


def moves(address, coin, amount, kind='transfer_asset'):
    return {'value': '0', 'scriptPubKey': {'type': kind, 'addresses': [address], 'asset': {'name': coin, 'amount': str(amount)}}}


class CheckTests(SharedTestCase):
    """What this copy signs for its own people: 10 EVR in, at least 40 APPLES out."""

    def setUp(self):
        super().setUp()
        self.party = Party(keys={MINE: 'key'}, change=MINE)
        self.request = OutsideRequest(gives={'EVR': '10'}, gets={'APPLES': '40'})
        self.spent = [pays(MINE, 30), moves(VAULT, 'APPLES', 500), pays(VAULT, 7)]
        self.made = [pays(VAULT, '17'), moves(VAULT, 'APPLES', 459), moves(MINE, 'APPLES', 41), pays(MINE, '19.99')]
        self.toll = 0
        self.answers['gettxout'] = lambda txid, _vout, _mempool: self.spent[int(txid)]
        self.enterContext(patch('Practice.elsewhere.coin_data', side_effect=lambda coin: {'name': coin, 'toll_amount': self.toll}))
        self.enterContext(patch('Wallet.rpc._resolve_fee_satoshis', return_value=1_000_000))
        self.enterContext(patch('Wallet.rpc._estimate_signed_tx_size_bytes', return_value=500))

    def check(self):
        made = {'vin': [{'txid': str(at), 'vout': 0} for at in range(len(self.spent))], 'vout': self.made}
        with patch.object(shared_swaps, '_decode', return_value=made):
            elsewhere._check('00', self.request, self.party)

    def refused(self):
        with self.assertRaises(elsewhere._NotAgreed) as caught:
            self.check()
        return str(caught.exception)

    def test_what_was_agreed(self):
        self.check()

    def test_takes_too_much(self):
        self.made[3] = pays(MINE, '19')
        self.made[0] = pays(VAULT, '17.99')
        self.assertIn('EVR', self.refused())

    def test_brings_too_little(self):
        self.made[2] = moves(MINE, 'APPLES', 39)
        self.assertIn('APPLES', self.refused())

    def test_brings_a_coin_with_nearly_the_same_name(self):
        self.made[2] = moves(MINE, 'APPLE5', 41)
        self.assertIn('APPLES', self.refused())

    def test_takes_another_coin_as_well(self):
        self.spent.append(moves(MINE, 'GOLD', 5))
        self.made.append(moves(THEIRS, 'GOLD', 5))
        self.assertIn('GOLD', self.refused())
        # Showing a control token or a badge is enough to make more coins or badges, so coming back is not enough.
        self.made[-1] = moves(MINE, 'GOLD', 5)
        self.assertIn('nothing to do with this', self.refused())

    def test_something_that_is_shown_has_to_come_back(self):
        self.request.gives['PRACTICE#LOAN-1'] = self.request.gets['PRACTICE#LOAN-1'] = '1'
        self.spent.append(moves(MINE, 'PRACTICE#LOAN-1', 1))
        self.made.append(moves(THEIRS, 'PRACTICE#LOAN-1', 1))
        self.assertIn('#LOAN-1', self.refused())
        self.made[-1] = moves(MINE, 'PRACTICE#LOAN-1', 1)
        self.check()

    def test_only_changes_the_badge_that_was_agreed_to(self):
        def mark(address, badge='#CLUB', kind='adding qualifier'):
            data = {'asset_name': badge, 'qualifier_type': kind, 'address': address}
            return {'value': 0, 'scriptPubKey': {'type': 'nullassetdata', 'addresses': [address], 'asset_data': data}}
        self.request.details = {'tag': {'badge': '#CLUB', 'addresses': [MINE], 'remove': False}}
        self.assertIn('badge', self.refused())
        for wrong in (
            [mark(THEIRS)], [mark(MINE, '#OTHER')], [mark(MINE, kind='removing qualifier')], [mark(MINE), mark(THEIRS)],
        ):
            self.made[4:] = wrong
            self.assertIn('badge', self.refused())
        self.made[4:] = [mark(MINE)]
        self.check()

    def test_burns_money_as_a_fee(self):
        self.made[0] = pays(VAULT, '16')
        self.assertIn('fee', self.refused())

    def test_takes_an_unusual_output_of_mine(self):
        self.spent.append({'value': '0', 'scriptPubKey': {'type': 'nulldata', 'addresses': [MINE]}})
        self.assertIn('ordinary', self.refused())

    def test_a_coin_that_is_not_known(self):
        self.spent.append(None)
        with self.assertRaises(shared_swaps.NodeAway):
            self.check()

    def test_the_new_item_must_be_there(self):
        self.request = OutsideRequest(gives={'EVR': '10'}, gets={}, ticket='#LOAN-')
        self.assertIn('new item', self.refused())
        self.made.append(moves(MINE, 'SITE/LOANS#LOAN-7', 1, kind='new_asset'))
        self.check()
        self.made[-1] = moves(THEIRS, 'SITE/LOANS#LOAN-7', 1, kind='new_asset')
        self.assertIn('new item', self.refused())


class AskTests(SharedTestCase):
    def setUp(self):
        super().setUp()
        self.request = OutsideRequest.objects.create(
            network_mode='testnet', user=self.user, site=SITE, kind='swap', summary='Swap', gives={}, gets={}, address=MINE,
        )

    def news(self, site=SITE, **message):
        return elsewhere._read_news(site, {'v': 1, 'ask': str(self.request.number), **message})

    def test_signs_once(self):
        self.answers['decoderawtransaction'] = lambda raw: {'vin': []}
        self.answers['signrawtransaction'] = lambda *_args: {'hex': 'aa'}
        with (
            patch.object(elsewhere, '_check'), patch.object(elsewhere, 'user_party', return_value=Party(keys={MINE: 'k'}, change=MINE)),
            patch.object(elsewhere, 'assert_broadcast_allowed'),
        ):
            self.assertEqual(self.news(raw='00')[1], {'v': 1, 'ask': str(self.request.number), 'tx': 'aa'})
            self.assertEqual(self.news(raw='11'), (True, None))
        self.request.refresh_from_db()
        self.assertEqual((self.request.status, self.request.half), ('signed', 'aa'))

    def test_what_was_not_agreed_ends_it(self):
        with (
            patch.object(elsewhere, '_check', side_effect=elsewhere._NotAgreed('Too much.')),
            patch.object(elsewhere, 'user_party', return_value=Party(keys={MINE: 'k'}, change=MINE)),
            patch.object(elsewhere, 'assert_broadcast_allowed'),
        ):
            self.assertEqual(self.news(raw='00'), (True, None))
        self.request.refresh_from_db()
        self.assertEqual((self.request.status, self.request.half), ('failed', ''))
        self.assertIn('Too much.', self.request.error)

    def test_only_the_site_that_was_asked_counts(self):
        self.news(site=nostr.public_key(nostr.new_key()), error='No.')
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'asked')
        self.news(error='No\x1b.')
        self.request.refresh_from_db()
        self.assertEqual((self.request.status, self.request.error), ('failed', 'The other site said: No.'))

    def test_a_silent_site(self):
        OutsideRequest.objects.update(created_at=timezone.now() - timedelta(hours=1))
        elsewhere.follow_requests(timezone.now())
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'unanswered')

    def test_one_at_a_time_and_only_when_it_is_sent(self):
        item = self.item()
        with patch.object(elsewhere, 'assert_broadcast_allowed'):
            with self.assertRaisesMessage(PracticeError, 'already asked'):
                elsewhere.ask(self.user, item, 'swap', {}, summary='', gives={}, gets={})
            self.request.delete()
            with (
                patch.object(elsewhere, 'user_party', return_value=Party(keys={MINE: 'k'}, change=MINE)),
                patch.object(elsewhere, 'spendable_outputs', return_value=[]),
                self.assertRaisesMessage(PracticeError, 'You need 5 GOLD'),
            ):
                elsewhere.ask(self.user, item, 'swap', {}, summary='', gives={'GOLD': Decimal(5)}, gets={})
        self.assertFalse(OutsideRequest.objects.exists())


class AnswerTests(SharedTestCase):
    """What this copy does for people of another one."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(elsewhere._waiting, clear=True))
        self.enterContext(patch.dict(elsewhere._doers, {'test': (self.do, False)}))
        self.enterContext(patch.object(shared_swaps, 'can_send', return_value=True))
        self.sent, self.done = [], []
        self.system = User.objects.create_user('system')
        wallet = UserWallet.objects.create(user=self.system, name='site', entropy=BIP39Entropy.generate(128), passphrase='')
        WalletAddress.objects.create(wallet=wallet, network_mode='testnet', address=VAULT, wif='', account=0, index=9)
        self.enterContext(patch('Listings.dec_service._ensure_system_user', return_value=self.system))
        self.enterContext(patch('Listings.dec_service._ensure_wallet', return_value=wallet))

    def do(self, user, key, values):
        self.done.append((user, key, values))

        def send(signed, txid):
            self.sent.append(signed)
            return ChainAction(txid=txid)
        return Prepared('00', ['vault key'], send)

    def question(self, **changes):
        return {
            'v': 1, 'ask': str(uuid.uuid4()), 'network': 'testnet', 'do': 'test', 'on': '3', 'with': {'amount': '5'},
            'person': 'ab' * 32, 'addresses': [MINE], **changes,
        }

    def say(self, message, is_old=False):
        return elsewhere.read_message(SITE, message, is_old)[1]

    def test_makes_it_for_an_account_without_a_wallet(self):
        question = self.question()
        self.assertEqual(self.say(question), {'v': 1, 'ask': question['ask'], 'raw': '00'})
        self.say(self.question(addresses=[THEIRS]))
        (user, key, values), (again, *_rest) = self.done
        self.assertEqual((user, key, values), (again, '3', {'amount': '5'}))
        self.assertFalse(user.is_active or user.has_usable_password() or hasattr(user, 'user_wallet'))
        self.assertEqual(OutsidePerson.objects.get().addresses, [THEIRS])

    def test_the_same_question_twice_makes_one_transaction(self):
        question = self.question()
        self.assertEqual(self.say(question), self.say(question))
        self.assertEqual(len(self.done), 1)

    def test_never_spends_from_its_own_vaults_for_a_stranger(self):
        self.assertIn('belongs to this site', self.say(self.question(addresses=[MINE, VAULT]))['error'])
        self.assertEqual(self.done, [])

    def test_questions_that_make_no_sense(self):
        for change in (
            {'do': 'delete'}, {'do': []}, {'on': 3}, {'with': []}, {'with': {'a': 1}}, {'with': {'a': 'é'}}, {'person': 'ann'},
            {'addresses': []}, {'addresses': ['x']}, {'addresses': [MINE] * 41}, {'network': 'mainnet'}, {'ask': 'x' * 36},
        ):
            answer = self.say(self.question(**change))
            self.assertTrue(answer is None or 'error' in answer, change)
        self.assertIsNone(self.say(self.question(), is_old=True))
        self.assertEqual(self.done, [])

    def test_too_many(self):
        with patch.object(elsewhere, 'MAX_REQUESTS', 2):
            answers = [self.say(self.question()) for _ in range(3)]
        self.assertIn('too many', answers[2]['error'])

    def finish(self, question, half='aa', body=None, complete=True):
        plain = {'version': 2, 'locktime': 0, 'vin': [{'txid': 'a', 'vout': 0, 'sequence': 1}], 'vout': []}
        with (
            patch.object(elsewhere, 'call', side_effect=lambda _method, raw: plain if raw == '00' else {**plain, **(body or {})}),
            patch.object(elsewhere, '_keys_sign', return_value=('bb', complete)) as sign,
            patch('Wallet.rpc.signed_transaction_id', return_value='cc'),
        ):
            answer = self.say({'v': 1, 'ask': question['ask'], 'tx': half})
        return answer, sign

    def test_signs_and_sends_its_own_transaction(self):
        self.say(question := self.question())
        answer, sign = self.finish(question)
        self.assertEqual((answer['txid'], self.sent), ('cc', ['bb']))
        sign.assert_called_once_with('aa', ['vault key'])
        self.assertIn('error', self.finish(question)[0])  # only once
        self.assertEqual(self.sent, ['bb'])

    def test_signs_nothing_else(self):
        for more in (
            {'body': {'vout': [{'value': 1}]}}, {'body': {'vin': []}}, {'body': {'locktime': 5}}, {'half': 'not hex'}, {'complete': False},
        ):
            self.say(question := self.question())
            answer, sign = self.finish(question, **more)
            self.assertIn('error', answer, more)
            if 'complete' not in more:
                sign.assert_not_called()
        self.assertIn('error', self.finish(self.question())[0])  # never asked for
        self.assertEqual(self.sent, [])


class OwnNotesTests(SharedTestCase):
    def test_tells_when_something_changes(self):
        with (
            patch.object(shared_swaps, 'can_send', return_value=True), patch.object(elsewhere, 'refresh_actions'),
            patch.object(elsewhere, '_own_items', side_effect=lambda: items),
        ):
            items = []
            self.assertEqual(elsewhere.own_events()[0], [])
            self.assertFalse(elsewhere.is_listening())
            cache.clear()
            items = [POOL]
            events, arrived = elsewhere.own_events()
            self.assertEqual(elsewhere.parse_note(events[0]['content']), ('testnet', [POOL]))
            self.assertEqual(len(elsewhere.own_events()[0]), 1)  # it has not arrived yet
            arrived({events[0]['id']})
            self.assertEqual(elsewhere.own_events()[0], [])
            self.assertTrue(elsewhere.is_listening())
            ChainAction.objects.create(user=self.user, kind='x', txid='1' * 64)
            items = []
            emptied, _arrived = elsewhere.own_events()
            self.assertEqual(elsewhere.parse_note(emptied[0]['content']), ('testnet', []))
            self.assertGreater(emptied[0]['created_at'], events[0]['created_at'])

    def test_names_no_person(self):
        self.assertFalse(TokenPool.objects.exists())
        self.assertNotIn('ann', elsewhere._person(self.user))
        self.assertEqual(elsewhere._person(self.user), elsewhere._person(self.user))
