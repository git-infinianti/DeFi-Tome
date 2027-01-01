"""Collecting coins with a proof of game, and paying with them. The network is replaced by a small ledger."""
import json
from datetime import timedelta
from decimal import Decimal
from itertools import cycle
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from Media.kubo_api import StorageUnavailable
from Chain import ledger
from Chain.ledger_testing import fake_storage
from Chain.models import LedgerEntry
from Chain.actions import fail_action, refresh_actions
from Chain.chain import (
    EVR, ISSUE_COSTS, AtomicTransaction, NodeUnavailable, Output, Party, ChainError, to_amount, to_sats,
)
from Chain.models import ChainAction, MainAsset
from Wallet.models import UserWallet, WalletAddress
from Wallet.rpc import TRANSACTION_ABSENT, BroadcastUncertain, TransactionRejected

from . import coin, game, options, proof
from .models import Garden, Keeper, Order, Payout, ProofEntry
from .test_game import FLAT, NOON, give_quib
from .test_round import play

SPARK, APPLES = 'PRACTICE/SPARK', 'APPLES'
CID = 'QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG'
FEE = Decimal('0.01')
AHEAD = TransactionRejected('txn-mempool-conflict')


class CoinTestCase(TestCase):
    def setUp(self):
        # Statements of the money record (Chain/ledger.py), which would otherwise look for an IPFS node.
        self.statements = self.enterContext(fake_storage([]))
        self.kinds = cycle(('pot', 'upkeep'))  # the two addresses of a new game
        self.anna = User.objects.create_user('anna')
        self.ben = User.objects.create_user('ben')
        self.staff = User.objects.create_user('staff', is_staff=True)
        self.site = UserWallet.objects.create(user=User.objects.create_user('site'), name='site', entropy='00' * 16)
        MainAsset.objects.create(root_name='PRACTICE', treasury=self.address('treasury'))
        self.units = {APPLES: 2}
        # Coins that more can be made of, and coin -> CID and CID -> metadata.
        self.reissuable, self.cids, self.published = set(), {}, {}
        self.supply = {}
        self.stored = []
        # (address, coin) -> satoshis, and what the network answers to the next transactions.
        self.ledger = {
            ('staff', EVR): to_sats(500), ('staff', APPLES): to_sats(1000), ('treasury', 'PRACTICE!'): to_sats(1),
            ('anna', EVR): to_sats(1), ('ben', EVR): to_sats(1),
        }
        self.answers = []
        self.signed = {}
        self.payers = []
        test = self

        def build(transaction):
            _picked, payer_evr = transaction._collect()
            payer_evr += test.issue_cost(transaction)
            transaction._pick(transaction.payer, EVR, payer_evr + to_sats(FEE))
            txid = f'{len(test.signed) + 1:064x}'
            test.signed[txid] = transaction
            return {'txid': txid, 'signed': txid, 'fee': FEE}

        for target, stand_in in {
            'Chain.chain.AtomicTransaction.build': build,
            'Chain.chain.spendable_outputs': self.outputs,
            'Chain.chain.call': self.call,
            'Chain.actions.submit_signed_transaction': self.submit,
            'Chain.actions.lookup_transaction': lambda txid: TRANSACTION_ABSENT,
            'Chain.actions.confirmations': lambda txid: None,
            'Quibloom.coin.spendable_outputs': self.outputs,
            'Quibloom.coin.user_party': lambda user: Party({user.username: 'key'}, user.username),
            'Quibloom.coin.user_addresses': lambda user: [user.username],
            'Quibloom.coin.new_vault': lambda: self.address(f'{next(self.kinds)}{Garden.objects.count() + 1}'),
            'Quibloom.coin.store_asset_metadata': self.store,
            'Quibloom.coin._resolve_fee_satoshis': lambda *args, **kwargs: to_sats(FEE),
            'Quibloom.coin.fetch_metadata_json': lambda cid: self.published[cid],
            'Quibloom.coin.call': self.call,
            'Quibloom.coin._resolve_burn_address': lambda key: 'burn',
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    # ---------- The stand-in for the network ----------

    def address(self, name):
        return WalletAddress.objects.create(
            wallet=self.site, network_mode='testnet', address=name, wif='key',
            account=0, index=WalletAddress.objects.count(), is_change=False,
        )

    def outputs(self, addresses, asset):
        return [
            Output(address, 0, address, asset, sats)
            for (address, name), sats in self.ledger.items() if name == asset and address in addresses and sats
        ]

    def call(self, method, coin_name):
        self.assertEqual(method, 'getassetdata')
        if coin_name in self.units:
            return {
                'name': coin_name, 'units': self.units[coin_name], 'amount': self.supply.get(coin_name, 1000),
                'reissuable': int(coin_name in self.reissuable), 'ipfs_hash': self.cids.get(coin_name, ''),
            }

    def store(self, document):
        if 'agreement' in document.get('practice', {}):
            # The metadata of a coin.
            cid = f'coin{len(self.published) + 1}'
            self.published[cid] = document
            return cid
        self.stored.append(document)
        return CID

    def submit(self, txid):
        answer = self.answers.pop(0) if self.answers else None
        if answer is not None:
            raise answer
        transaction = self.signed[txid]
        payer = transaction.payer.addresses[0]
        self.payers.append(payer)
        moves = [(sender.addresses[0], to, asset, sats) for sender, to, asset, sats, *_rest in transaction.moves]
        if transaction.issue:
            self.issue(transaction.issue)
        for sender, to, asset, sats in moves:
            self.add(sender, asset, -sats)
            self.add(to, asset, sats)
        self.add(payer, EVR, -to_sats(FEE) - self.issue_cost(transaction))
        if transaction.payer.spend_all:
            rest = self.ledger[payer, EVR]
            self.add(payer, EVR, -rest)
            self.add(transaction.payer.change, EVR, rest)

    def issue(self, issue):
        name = issue['name']
        if issue['kind'] == 'reissue':
            self.supply[name] = Decimal(self.supply.get(name, 1000)) + issue['quantity']
        else:
            self.units[name], self.supply[name] = issue['units'], issue['quantity']
            if issue['kind'] == 'sub':
                self.add(issue['to'], f'{name}!', to_sats(1))
        self.cids[name] = issue['cid'] or self.cids.get(name, '')
        (self.reissuable.add if issue['reissuable'] else self.reissuable.discard)(name)
        self.add(issue['to'], name, to_sats(issue['quantity']))

    def issue_cost(self, transaction):
        return ISSUE_COSTS[transaction.issue['kind']][1] if transaction.issue else 0

    def add(self, address, asset, sats):
        self.ledger[address, asset] = self.ledger.get((address, asset), 0) + sats

    # ---------- Helpers ----------

    def held(self, address, asset=SPARK):
        return to_amount(self.ledger.get((address, asset), 0))

    def confirm(self):
        ChainAction.objects.filter(status=ChainAction.STATUS_SENT).update(status=ChainAction.STATUS_CONFIRMED)

    def create(self, **changes):
        values = {**options.to_json({**options.defaults(), **FLAT}), 'burn_percent': '50', **changes.pop('options', {})}
        garden = coin.create_garden(self.staff, **{'title': 'Meadow', 'coin_choice': 'new', 'options': values, **changes})
        self.confirm()
        coin.refresh_garden(garden)
        self.payers.clear()
        return garden

    def orchard(self, deposit='500', **changes):
        """A game with an existing coin that has 2 decimal places."""
        return self.create(title='Orchard', coin_choice='existing', coin=APPLES, deposit=deposit, **changes)

    def keeper(self, user, garden=None):
        return game.keeper_for(garden or self.garden, user)

    def earn(self, user, amount, garden=None):
        keeper = self.keeper(user, garden)
        sats = to_sats(amount)
        ProofEntry.objects.create(keeper=keeper, kind=ProofEntry.KIND_ROUND, amount_sats=sats, data={})
        Keeper.objects.filter(pk=keeper.pk).update(earned_sats=keeper.earned_sats + sats)

    def earned(self, user, garden=None):
        return to_amount(self.keeper(user, garden).earned_sats)

    def open_entries(self, user, garden=None):
        return proof.open_entries(self.keeper(user, garden)).count()

    def bag(self, user, item):
        return self.keeper(user).bag.get(item, 0)

    def give(self, user, amount, asset=SPARK):
        self.add('bank', asset, -to_sats(amount))
        self.add(user.username, asset, to_sats(amount))

    def resolve_later(self):
        """Look again at open transactions, long after they were sent."""
        with patch('Chain.actions.STILL_SENDING', timedelta(minutes=-1)):
            refresh_actions()

    def refuses(self, text, function, *args):
        with self.assertRaisesMessage(ChainError, text):
            function(*args)


class CreateTests(CoinTestCase):
    def test_a_new_coin_goes_to_the_fund(self):
        garden = coin.create_garden(
            self.staff, title=' The  Meadow ', coin_choice='new', new_name='glow', new_supply='5000', new_units='1',
            options=options.to_json({**options.defaults(), 'per_catch': Decimal('0.5')}),
        )
        self.assertEqual(
            (garden.title, garden.coin, garden.coin_name, garden.units, garden.is_new_coin, garden.status),
            ('The Meadow', 'PRACTICE/GLOW', 'Glow', 1, True, Garden.STATUS_SETTING_UP),
        )
        self.assertEqual(garden.rules['per_catch'], Decimal('0.5'))
        self.assertEqual(self.held('pot1', 'PRACTICE/GLOW'), 5000)
        metadata = self.published[garden.metadata_cid]
        terms = metadata['practice']
        self.assertEqual((terms['fund'], terms['options'], terms['rules_hash']), ('pot1', garden.options, garden.rules_hash))
        self.assertEqual((metadata['symbol'], metadata['name'], metadata['type']), ('PRACTICE/GLOW', 'Glow', 'Tokens'))
        # Reissuable, as the site's setting for new coins says by default.
        self.assertEqual((terms['supply'], terms['more_can_be_made'], self.reissuable), ('5000', True, {'PRACTICE/GLOW'}))
        self.assertEqual(garden.rules_hash, proof.rules_hash(garden.options, garden.coin))
        self.refuses('being set up', coin.require_open, garden)
        self.confirm()
        self.assertEqual(coin.require_open(garden).status, Garden.STATUS_OPEN)

    def test_a_new_coin_is_fixed_when_the_site_says_so(self):
        from Settings import coin_supply
        with fake_storage():
            coin_supply.set_fixed(True, self.staff)
        garden = self.create()
        self.assertEqual((self.published[garden.metadata_cid]['practice']['more_can_be_made'], self.reissuable), (False, set()))
        # What the admin chose wins over the setting.
        garden = self.create(title='Other', new_name='GLOW', reissuable=True)
        self.assertEqual((self.published[garden.metadata_cid]['practice']['more_can_be_made'], self.reissuable), (True, {'PRACTICE/GLOW'}))

    def test_the_details_of_a_new_coin(self):
        details = {**coin.default_details('Meadow', 'PRACTICE/SPARK'), 'name': 'Shiny', 'issuer': 'Anna', 'forsale': True}
        garden = self.create(details=details, reissuable=True, options={'burn_percent': '0', 'upkeep_burn_percent': '0'})
        metadata = self.published[garden.metadata_cid]
        self.assertEqual({key: metadata[key] for key in details}, details)
        terms = {key: value for key, value in metadata['practice'].items() if key != 'money'}  # the money record explains burns
        self.assertNotIn('burn', str(terms).replace('burn_percent', ''))
        self.assertEqual((metadata['practice']['more_can_be_made'], self.reissuable), (True, {SPARK}))
        count = len(self.published)
        for wrong in ({'website_url': 'no'}, {'symbol': 'OTHER'}, {'colour': 'red'}):
            self.refuses('etadata', lambda: self.create(title='Other', new_name='GLOW', details=wrong))
        with patch('Quibloom.coin.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('Nothing was sent', lambda: self.create(title='Other', new_name='GLOW'))
        self.assertEqual((len(self.published), self.payers, Garden.objects.count()), (count, [], 1))

    def test_the_part_that_is_destroyed(self):
        def read(value):
            return options.to_json(options.read({**options.to_json(options.defaults()), 'burn_percent': value}, 0))
        self.assertEqual(options.to_json(options.defaults())['burn_percent'], '0')
        for typed, stored in (('0', '0'), ('0.00', '0'), ('2.50', '2.5'), (' 33.33 ', '33.33'), ('100', '100'), ('10', '10')):
            self.assertEqual(read(typed)['burn_percent'], stored)
        for wrong in ('', 'x', '-1', '100.01', '2.555', 'NaN'):
            with self.assertRaises(options.OptionError):
                read(wrong)
        # A game from when it was a whole number keeps its fingerprint.
        old = {**read('0'), 'burn_percent': 50}
        self.assertEqual(options.from_json(old)['burn_percent'], 50)
        self.assertNotEqual(proof.rules_hash(old, SPARK), proof.rules_hash({**old, 'burn_percent': '50'}, SPARK))

    def test_an_existing_coin_is_deposited(self):
        garden = self.orchard()
        self.assertEqual((garden.coin_name, garden.units, garden.is_new_coin, garden.metadata_cid), (APPLES, 2, False, ''))
        self.assertEqual(self.held('pot1', APPLES), 500)
        coin.deposit(self.staff, garden, '12.5')
        self.assertEqual(self.held('pot1', APPLES), Decimal('512.5'))

    def test_what_cannot_be_created(self):
        self.create()
        for changes, message in (
            ({'title': ' '}, 'title'), ({'title': 'meadow'}, 'already is a game'),
            ({'coin_choice': ''}, 'Choose a new coin'),
            ({}, 'already exists'), ({'new_name': '1X'}, 'name of the coin'), ({'new_name': 'A__B'}, 'name of the coin'),
            ({'new_name': 'X' * 14}, 'name of the coin'),
            ({'new_name': 'GLOW', 'new_supply': '1.5'}, 'number of coins'),
            ({'new_name': 'GLOW', 'new_supply': '21000000001'}, 'number of coins'),
            ({'new_name': 'GLOW', 'new_units': '9'}, 'decimal'),
            ({'new_name': 'GLOW', 'options': {'per_catch': '0.5'}}, 'whole numbers'),
            ({'coin_choice': 'existing', 'coin': ''}, 'Choose a coin'),
            ({'coin_choice': 'existing', 'coin': 'X#1'}, 'ordinary coin'),
            ({'coin_choice': 'existing', 'coin': APPLES}, 'more than zero'),
            ({'coin_choice': 'existing', 'coin': APPLES, 'deposit': '1.001'}, '2 decimal places'),
            ({'coin_choice': 'existing', 'coin': APPLES, 'deposit': '5000'}, 'You need 5000 APPLES'),
        ):
            with self.subTest(changes):
                self.refuses(message, lambda: self.create(**{'title': 'Other', **changes}))
        self.assertEqual(Garden.objects.count(), 1)

    def test_a_refused_game_frees_its_title(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', self.create)
        failed = Garden.objects.get()
        self.assertEqual(failed.status, Garden.STATUS_FAILED)
        self.refuses('could not be set up', coin.collect, failed, self.anna)
        self.assertEqual(self.create().title, 'Meadow')

    def test_only_a_new_coin_needs_the_main_asset(self):
        MainAsset.objects.all().delete()
        self.refuses('Counting House is not set up', self.create)
        self.assertEqual(self.orchard().coin, APPLES)

    def test_stats(self):
        garden = self.orchard()
        self.give(self.anna, 100, APPLES)
        coin.buy(garden, self.anna, {'cloth': 2})
        self.earn(self.ben, '12.5', garden)
        coin.collect(garden, self.ben)
        self.confirm()
        self.assertEqual(coin.garden_stats(garden), {
            'supply': 1000, 'pot': Decimal('493.5'), 'burned': 6, 'paid_out': Decimal('12.5'),
            'upkeep': 0, 'upkeep_held': 0, 'players': 2,
        })
        self.assertEqual(self.payers, ['anna', 'ben'])
        self.assertEqual(coin.wallet_amount(garden, self.anna), 88)


class MakeMoreTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.garden = self.create(reissuable=True, new_supply='1000', details={'name': 'Shiny', 'issuer': 'Anna'})

    def info(self, garden=None, user=None):
        found = coin.supply_info(garden or self.garden, user or self.staff)
        return found['supply'], found['reissuable'], found['can_make_more']

    def test_more_goes_to_the_fund(self):
        self.assertEqual(self.info(), (1000, True, True))
        first, evr = self.garden.metadata_cid, self.held('staff', EVR)
        action = coin.make_more(self.staff, self.garden, '250')
        self.assertEqual((self.held('pot1'), self.held('pot1', f'{SPARK}!'), self.payers), (1250, 1, ['staff']))
        self.assertEqual(evr - self.held('staff', EVR), 100 + FEE)
        self.assertEqual(action.details['amount'], '250')
        self.assertIn('being made right now', coin.supply_info(self.garden, self.staff)['why_not'])
        self.refuses('being made right now', coin.make_more, self.staff, self.garden, '1')
        self.assertEqual(coin.supply_info(self.garden)['added'], [])
        self.confirm()
        self.garden.refresh_from_db()
        before, after = self.published[first], self.published[self.garden.metadata_cid]
        self.assertEqual({**after, 'practice': None}, {**before, 'practice': None})
        terms = after['practice']
        self.assertEqual((terms['supply'], terms['first_supply'], terms['more_can_be_made']), ('1250', '1000', True))
        self.assertEqual(terms['rules_hash'], self.garden.rules_hash)
        [added] = coin.supply_info(self.garden)['added']
        self.assertEqual((added['amount'], added['final'], self.info()), (250, False, (1250, True, True)))
        # Both mints are lines of the money record, and the new details say so, with the head of the record before this one.
        made = LedgerEntry.objects.filter(kind='mint').order_by('number')
        self.assertEqual([(line.amount, line.place) for line in made], [(1000, f'quibloom:{self.garden.pk}'), (250, f'quibloom:{self.garden.pk}')])
        self.assertEqual(made[1].action, action)
        self.assertEqual((terms['money']['made_in_all'], terms['money']['destroyed_in_all']), ('1250', '0'))
        self.assertEqual(terms['money']['record']['head'], made[0].digest)
        self.assertEqual(self.published[first]['practice']['money']['made_in_all'], '1000')

    def test_the_last_time(self):
        self.refuses('more than zero', coin.make_more, self.staff, self.garden, '0')
        coin.make_more(self.staff, self.garden, '0', final=True)
        self.confirm()
        self.garden.refresh_from_db()
        self.assertFalse(self.published[self.garden.metadata_cid]['practice']['more_can_be_made'])
        self.assertEqual((self.info(), self.held('pot1')), ((1000, False, False), 1000))
        self.refuses('No more Spark can ever be made', coin.make_more, self.staff, self.garden, '5')

    def test_what_cannot_be_made(self):
        for amount, message in (
            ('x', 'must be a number'), ('1.5', 'whole numbers'), ('-1', 'more than zero'),
            ('20999999001', 'at most 20999999000 more'),
        ):
            self.refuses(message, coin.make_more, self.staff, self.garden, amount)
        self.refuses('You need 100.01 EVR', coin.make_more, self.anna, self.garden, '5')
        with patch('Quibloom.coin.fetch_metadata_json', side_effect=ValueError('off')):
            self.refuses('could not be read', coin.make_more, self.staff, self.garden, '5')
        with patch('Quibloom.coin.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('Nothing was sent', coin.make_more, self.staff, self.garden, '5')
        first = self.garden.metadata_cid
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', coin.make_more, self.staff, self.garden, '5')
        self.garden.refresh_from_db()
        self.assertEqual((self.garden.metadata_cid, self.payers, self.held('pot1')), (first, [], 1000))

    def test_a_coin_of_the_admin(self):
        garden = self.orchard()
        self.refuses('No more APPLES can ever be made', coin.make_more, self.staff, garden, '5')
        self.reissuable.add(APPLES)
        self.cids[APPLES] = 'theirs'
        self.refuses('Only someone who has APPLES!', coin.make_more, self.staff, garden, '5')
        self.ledger['staff', f'{APPLES}!'] = to_sats(1)
        self.assertFalse(self.info(garden, self.anna)[2])
        coin.make_more(self.staff, garden, '5.25')
        self.assertEqual((self.held(garden.pot.address, APPLES), self.held('staff', APPLES)), (Decimal('505.25'), 500))
        self.assertEqual((self.held('staff', f'{APPLES}!'), self.cids[APPLES], garden.metadata_cid), (1, 'theirs', ''))

    def test_two_games_with_one_coin(self):
        self.give(self.staff, 100)
        second = self.create(title='Second', coin_choice='existing', coin=SPARK, deposit='50')
        self.refuses('made for the game Meadow', coin.make_more, self.staff, second, '5')

    def test_evr_belongs_to_the_network(self):
        garden = self.create(title='River', coin_choice='existing', coin=EVR, deposit='20')
        self.assertEqual(self.info(garden), (None, False, False))
        self.refuses('belongs to the network', coin.make_more, self.staff, garden, '5')


class CollectTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.garden = self.create()

    def test_a_payout_carries_its_proof(self):
        self.earn(self.anna, 12)
        self.earn(self.anna, 8)
        payout = coin.collect(self.garden, self.anna)
        self.assertEqual((payout.amount, payout.proof_cid, self.payers), (20, CID, ['anna']))
        self.assertEqual(self.held('anna'), 20)
        self.assertEqual((payout.entries.count(), self.open_entries(self.anna), self.earned(self.anna)), (2, 0, 0))
        self.assertEqual(self.stored, [payout.proof])
        self.assertEqual((payout.proof['to'], payout.proof['amount']), ('anna', '20'))
        *_rest, message, _expires = list(self.signed.values())[-1].moves[0]
        self.assertEqual(message, CID)
        self.refuses('from 10 Spark on', coin.collect, self.garden, self.anna)

    def test_a_real_round_and_real_care(self):
        moment = [NOON]
        with patch('Quibloom.game.timezone.now', lambda: moment[0]):
            give_quib(self.garden, self.anna)
            game.act(self.garden, self.anna, 'hatch', {'utc_offset': 0})
            moment[0] += timedelta(hours=5)
            drawn = game.act(self.garden, self.anna, 'round_start', {'width': 300, 'height': 400})[1]['round']
            played = play(drawn['seed'], drawn['width'], drawn['height'], drawn['net'], every=12)
            moment[0] += timedelta(seconds=played.clock / 60 + 1)
            game.act(self.garden, self.anna, 'round_end', {'taps': played.taps, 'end': played.clock})
            payout = coin.collect(self.garden, self.anna)
        ok, findings = proof.check_proof(payout.proof)
        self.assertTrue(ok, findings)
        self.assertEqual({entry['kind'] for entry in payout.proof['entries']}, {'care', 'round'})
        self.assertGreater(self.earned(self.anna), 0)

    def test_without_ipfs_nothing_is_paid(self):
        self.earn(self.anna, 50)
        with patch('Quibloom.coin.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('stays yours', coin.collect, self.garden, self.anna)
        self.assertEqual((self.earned(self.anna), self.open_entries(self.anna), self.held('anna')), (50, 1, 0))

    def test_a_refused_payout_gives_everything_back_once(self):
        self.earn(self.anna, 50)
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', coin.collect, self.garden, self.anna)
        for _again in range(2):
            self.assertEqual((self.earned(self.anna), self.open_entries(self.anna), self.held('anna')), (50, 1, 0))
            fail_action(Payout.objects.get().action, 'again')
        coin.collect(self.garden, self.anna)
        self.assertEqual(self.stored[0], self.stored[1])

    def test_a_lost_answer_keeps_the_coins_aside(self):
        self.earn(self.anna, 50)
        self.answers = [BroadcastUncertain('lost'), TransactionRejected('no')]
        self.assertEqual(coin.collect(self.garden, self.anna).action.status, ChainAction.STATUS_SENDING)
        self.assertEqual((self.earned(self.anna), self.open_entries(self.anna)), (0, 0))
        self.refuses('from 10 Spark on', coin.collect, self.garden, self.anna)
        self.resolve_later()
        self.assertEqual((self.earned(self.anna), self.open_entries(self.anna)), (50, 1))

    def overtaken(self, meanwhile):
        """Something happens after the proof was made, and before the payment is saved."""
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                meanwhile()
            return build(transaction)
        return patch('Chain.chain.AtomicTransaction.build', slow)

    def test_collecting_twice_at_once_pays_once(self):
        self.earn(self.anna, 50)
        with self.overtaken(lambda: coin.collect(self.garden, self.anna)):
            self.refuses('already collected', coin.collect, self.garden, self.anna)
        self.assertEqual((self.held('anna'), self.earned(self.anna), Payout.objects.count()), (50, 0, 1))

    def test_collecting_only_what_was_left_over_pays_once(self):
        self.earn(self.anna, 50)
        self.ledger['pot1', SPARK] = to_sats(20)
        coin.collect(self.garden, self.anna)
        self.ledger['pot1', SPARK] = to_sats(100)
        with self.overtaken(lambda: coin.collect(self.garden, self.anna)):
            self.refuses('already collected', coin.collect, self.garden, self.anna)
        self.assertEqual((self.held('anna'), self.earned(self.anna), Payout.objects.count()), (50, 0, 2))
        self.assertEqual((self.stored[-1]['carried_in'], self.stored[-1]['entries']), ('30', []))

    def test_what_is_earned_meanwhile_waits_for_the_next_proof(self):
        self.earn(self.anna, 50)
        with self.overtaken(lambda: self.earn(self.anna, 15)):
            payout = coin.collect(self.garden, self.anna)
        self.assertEqual((payout.amount, payout.entries.count()), (50, 1))
        self.assertEqual((self.earned(self.anna), self.open_entries(self.anna)), (15, 1))
        self.assertEqual(coin.collect(self.garden, self.anna).proof['carried_in'], '0')

    def test_someone_else_was_just_ahead(self):
        self.earn(self.anna, 50)
        self.answers = [AHEAD]
        self.assertEqual(coin.collect(self.garden, self.anna).amount, 50)
        self.assertEqual((self.held('anna'), self.earned(self.anna)), (50, 0))
        self.earn(self.anna, 50)
        self.answers = [AHEAD, AHEAD]
        self.refuses('ahead of you', coin.collect, self.garden, self.anna)
        self.assertEqual(self.earned(self.anna), 50)

    def test_an_almost_empty_fund(self):
        self.earn(self.anna, 50)
        self.ledger['pot1', SPARK] = to_sats(30)
        payout = coin.collect(self.garden, self.anna)
        self.assertEqual((payout.amount, payout.proof['carried_out']), (30, '20'))
        self.assertEqual(self.earned(self.anna), 20)
        self.refuses('fund is empty', coin.collect, self.garden, self.anna)

    def test_what_the_coin_cannot_be_split_into_is_kept(self):
        garden = self.orchard()
        self.earn(self.anna, '12.34567891', garden)
        payout = coin.collect(garden, self.anna)
        self.assertEqual((payout.amount, payout.proof['carried_out']), (Decimal('12.34'), '0.00567891'))
        self.assertEqual(self.earned(self.anna, garden), Decimal('0.00567891'))
        self.assertEqual(self.held('anna', APPLES), Decimal('12.34'))

    def test_games_are_separate(self):
        garden = self.orchard()
        self.earn(self.anna, 50, garden)
        self.refuses('You have earned 0 so far', coin.collect, self.garden, self.anna)
        coin.collect(garden, self.anna)
        self.assertEqual((self.held('anna'), self.held('anna', APPLES)), (0, 50))

    def test_a_paused_game_still_pays(self):
        self.earn(self.anna, 50)
        coin.set_paused(self.garden, True)
        self.refuses('is paused', coin.buy, self.garden, self.anna, {'cloth': 1})
        self.assertEqual(coin.collect(self.garden, self.anna).amount, 50)
        coin.set_paused(self.garden, False)
        self.assertEqual(coin.require_open(self.garden), self.garden)

    def test_many_small_payments_are_joined(self):
        self.earn(self.anna, 50)
        outputs = self.outputs

        def pieces(addresses, asset):
            if addresses == ['anna'] and asset == SPARK:
                return [Output('small', index, 'anna', SPARK, to_sats(10)) for index in range(150)]
            return outputs(addresses, asset)
        with patch('Quibloom.coin.spendable_outputs', pieces), patch('Chain.chain.spendable_outputs', pieces):
            coin.collect(self.garden, self.anna)
        moves = [(sender.change, to, sats) for sender, to, _coin, sats, *_rest in list(self.signed.values())[-1].moves]
        self.assertEqual(moves, [('pot1', 'anna', to_sats(50)), ('anna', 'anna', to_sats(1000))])


class EvrGameTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.garden = self.create(coin_choice='existing', coin=EVR, deposit='20')

    def test_the_proof_goes_in_a_note(self):
        self.earn(self.anna, 15)
        coin.collect(self.garden, self.anna)
        sent = list(self.signed.values())[-1]
        self.assertEqual((sent.moves[0][4], sent.note), ('', coin.cid_digest(CID)))
        self.assertEqual(len(sent.note), 64)
        self.assertEqual((self.held('anna', EVR), self.held('pot1', EVR)), (16 - FEE, 5))

    def test_the_whole_fund_is_for_rewards(self):
        self.earn(self.anna, 50)
        self.assertEqual(coin.collect(self.garden, self.anna).amount, 20)
        self.assertEqual((self.held('pot1', EVR), self.payers), (0, ['anna']))

    def test_buying_with_evr(self):
        self.give(self.anna, 10, EVR)
        coin.buy(self.garden, self.anna, {'cloth': 1})
        self.assertEqual((self.held('anna', EVR), self.held('burn', EVR), self.held('pot1', EVR)), (5 - FEE, 3, 23))

    def test_a_player_without_change_for_the_fee(self):
        self.give(self.anna, 5, EVR)
        self.refuses('You need 6.01 EVR for this, including network costs', coin.buy, self.garden, self.anna, {'cloth': 1})


class FeeTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.garden = self.create()
        self.earn(self.anna, 50)

    def test_the_player_pays_every_fee(self):
        self.add('pot1', EVR, to_sats(7))
        coin.collect(self.garden, self.anna)
        coin.buy(self.garden, self.anna, {'cloth': 1})
        self.assertEqual((self.payers, self.held('anna', EVR), self.held('pot1', EVR)), (['anna'] * 2, 1 - 2 * FEE, 7))

    def test_without_evr_the_coins_wait(self):
        self.give(self.anna, 6)
        for held, message in ((0, 'and you have none'), (FEE / 2, 'You need 0.01 EVR for this')):
            self.ledger['anna', EVR] = to_sats(held)
            self.refuses(message, coin.collect, self.garden, self.anna)
            self.refuses(message, coin.buy, self.garden, self.anna, {'cloth': 1})
            self.assertEqual((self.earned(self.anna), self.open_entries(self.anna), self.held('anna')), (50, 1, 6))
        self.assertEqual(self.payers, [])
        self.ledger['anna', EVR] = to_sats(1)
        self.assertEqual(coin.collect(self.garden, self.anna).amount, 50)

    def test_fees_are_shown_before_paying(self):
        shown = coin.fee_estimates(self.garden, self.anna)
        self.assertEqual(set(shown), {'collect', 'buy', 'upkeep', 'interest', 'take_out', 'bring_in', 'swap', 'wallet_evr'})
        self.assertEqual((shown.pop('wallet_evr'), self.payers), (1, []))
        self.assertTrue(all(0 < fee < FEE * 5 / 4 for fee in shown.values()))

    def test_no_answer_from_the_node_is_not_a_missing_fee(self):
        with patch('Chain.chain.spendable_outputs', side_effect=NodeUnavailable('no answer')):
            self.refuses('no answer', coin.collect, self.garden, self.anna)


class BuyTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.garden = self.create()
        self.give(self.anna, 10_000)
        self.keeper(self.anna)

    def buy(self, user, items, garden=None):
        return coin.buy(garden or self.garden, user, items)

    def test_half_is_burned_and_the_rest_goes_back(self):
        pot = self.held('pot1')
        order = self.buy(self.anna, {'sun_drop': 3, 'cloth': 2, 'spark_net': 0})
        self.assertEqual((order.total, order.burned, order.items), (27, 13, {'sun_drop': 3, 'cloth': 2}))
        self.assertIsNotNone(order.delivered_at)
        self.assertEqual((self.held('burn'), self.held('pot1') - pot, self.held('anna')), (13, 14, 9973))
        self.assertEqual((self.bag(self.anna, 'sun_drop'), self.bag(self.anna, 'cloth')), (7, 5))
        coin.deliver_paid()
        self.assertEqual(self.bag(self.anna, 'sun_drop'), 7)
        # The burn is a line of the money record, and carries its statement in its own transfer.
        line = LedgerEntry.objects.get(kind='burn')
        self.assertEqual((line.coin, line.amount, line.action, line.txid), (self.garden.coin, 13, order.action, order.action.txid))
        burn = next(move for move in list(self.signed.values())[-1].moves if move[1] == 'burn')
        self.assertEqual(burn[4], line.cid)
        facts = json.loads(line.statement)
        self.assertEqual((facts['by'], facts['facts']['rule'], facts['facts']['percent']), ('anna', 'burn_percent', '50'))
        self.assertEqual(ledger.totals(self.garden.coin), (1_000_000_000, 13))

    def test_each_game_has_its_own_prices_and_burning(self):
        for part, burned in ((0, 0), (100, Decimal('0.15')), ('2.5', 0), ('33.33', Decimal('0.04'))):
            garden = self.create(
                title=f'Burns {part}', coin_choice='existing', coin=APPLES, deposit='10',
                options={'burn_percent': part, 'price_cloth': '0.15'},
            )
            self.give(self.anna, 1, APPLES)
            before = self.held('burn', APPLES), self.held(garden.pot.address, APPLES)
            order = self.buy(self.anna, {'cloth': 1}, garden)
            self.assertEqual((order.total, order.burned), (Decimal('0.15'), burned))
            self.assertEqual(self.held('burn', APPLES) - before[0], burned)
            self.assertEqual(self.held(garden.pot.address, APPLES) - before[1], Decimal('0.15') - burned)

    def test_what_cannot_be_bought(self):
        for basket in (None, [], {'gold': 1}, {'cloth': -1}, {'cloth': 1.5}, {'cloth': True}, {'cloth': '1'}):
            self.refuses('not for sale', self.buy, self.anna, basket)
        self.refuses('Choose something', self.buy, self.anna, {'cloth': 0})
        self.refuses('has room for 17 more', self.buy, self.anna, {'cloth': 18})
        self.refuses('This costs 6 Spark, and you have 0', self.buy, self.ben, {'cloth': 1})
        self.assertFalse(Order.objects.exists())

    def test_a_refused_payment_delivers_nothing(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', self.buy, self.anna, {'cloth': 1})
        coin.deliver_paid()
        self.assertEqual((self.bag(self.anna, 'cloth'), self.held('anna')), (3, 10_000))

    def test_a_lost_answer_delivers_later_and_keeps_room(self):
        self.answers = [BroadcastUncertain('lost')]
        order = self.buy(self.anna, {'cloth': 17})
        self.assertIsNone(order.delivered_at)
        self.assertEqual(self.bag(self.anna, 'cloth'), 3)
        self.refuses('no room for another', self.buy, self.anna, {'cloth': 1})
        ChainAction.objects.filter(pk=order.action_id).update(status=ChainAction.STATUS_SENT)
        coin.deliver_paid(user=self.ben)
        coin.deliver_paid(self.orchard())
        self.assertEqual(self.bag(self.anna, 'cloth'), 3)
        coin.deliver_paid(self.garden, self.anna)
        coin.deliver_paid()
        self.assertEqual(self.bag(self.anna, 'cloth'), 20)

    def test_items_wait_when_a_gift_filled_the_bag(self):
        self.answers = [BroadcastUncertain('lost')]
        order = self.buy(self.anna, {'cloth': 17})
        ChainAction.objects.filter(pk=order.action_id).update(status=ChainAction.STATUS_CONFIRMED)
        game.add_items(self.keeper(self.anna), {'cloth': 1})
        coin.deliver_paid()
        self.assertEqual(self.bag(self.anna, 'cloth'), 4)
        game.remove_items(self.keeper(self.anna), {'cloth': 1})
        coin.deliver_paid()
        self.assertEqual(self.bag(self.anna, 'cloth'), 20)

    def test_a_payment_that_fails_after_all_takes_the_items_back(self):
        order = self.buy(self.anna, {'cloth': 5, 'spark_net': 1})
        game.remove_items(self.keeper(self.anna), {'cloth': 6})
        fail_action(order.action, 'lost')
        fail_action(order.action, 'lost')
        self.assertEqual((self.bag(self.anna, 'cloth'), self.bag(self.anna, 'spark_net')), (0, 0))
        coin.deliver_paid()
        self.assertEqual(self.bag(self.anna, 'spark_net'), 0)

    def test_the_command_settles_everything(self):
        self.answers = [None, BroadcastUncertain('lost')]
        values = options.to_json(options.defaults())
        garden = coin.create_garden(
            self.staff, title='New', coin_choice='existing', coin=APPLES, deposit='5', options=values,
        )
        self.buy(self.anna, {'cloth': 1})
        with patch('Chain.actions.confirmations', return_value=1):
            out = StringIO()
            call_command('refresh_quibloom', stdout=out)
        garden.refresh_from_db()
        self.assertEqual((garden.status, self.bag(self.anna, 'cloth')), (Garden.STATUS_OPEN, 4))
        self.assertIn('0 games are being set up, and 0 purchases', out.getvalue())
