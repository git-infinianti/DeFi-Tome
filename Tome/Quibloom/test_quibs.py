"""Quibs as assets: paid for, burned, taken out and brought in. The network is replaced by a small ledger."""
import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from itertools import count
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.core.management import call_command
from django.test import override_settings

from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain.actions import fail_action
from Chain.chain import EVR, AtomicTransaction, NodeUnavailable, to_amount, to_sats
from Chain.models import ChainAction
from Wallet.rpc import BroadcastUncertain, TransactionRejected
from Tome.rpc_client import get_current_network_mode

from . import art, coin, draw, game, options, proof, quibs, trait_stats, upkeep
from .care import DAY, EGG, GONE
from .models import Keeper, Quib, QuibMove, Upkeep
from .test_coin import AHEAD, CID, FEE, SPARK, CoinTestCase
from Chain.models import LedgerEntry

from .test_game import NOON, UPKEEP_IN_COIN
from .test_draw import TEST_BLOCK

COST = 5 + FEE + quibs.BURN_RESERVE
PICTURE = 'QmPictureJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPb'


class QuibTestCase(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.moment = NOON
        self.block_tip, self.block_hash = TEST_BLOCK['tip_height'], TEST_BLOCK['hash']
        self.pictures = []
        self.vaults = count(1)
        for target, stand_in in {
            'Quibloom.game.timezone.now': lambda: self.moment,
            'Quibloom.quibs.spendable_outputs': self.outputs,
            'Quibloom.quibs.balance': self.held,
            'Quibloom.fund.balance': self.held,
            'Quibloom.interest.balance': self.held,
            'Quibloom.quibs.holds': lambda addresses, asset: any(self.held(address, asset) for address in addresses),
            'Quibloom.quibs.user_party': lambda user: coin.user_party(user),
            'Quibloom.quibs.user_addresses': lambda user: [user.username],
            'Quibloom.quibs.call': self.call,
            'Quibloom.quibs.store_asset_metadata': self.store,
            'Quibloom.quibs.KuboAPIUploader.upload_bytes': self.upload,
            'Quibloom.quibs._resolve_burn_address': lambda key: 'burn',
            'Quibloom.quibs.new_vault': lambda: self.address(f'vault{next(self.vaults)}'),
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.garden = self.create()
        self.ledger['anna', EVR] = to_sats(20)

    def before_evr(self):
        """As if the game had been opened when upkeep was in its own coin."""
        self.garden.options = options.to_json({**self.garden.rules, **UPKEEP_IN_COIN})
        self.garden.upkeep_vault = None
        self.garden.save()
        self.garden = type(self.garden).objects.get(pk=self.garden.pk)

    def upload(self, content, **_options):
        self.pictures.append(content)
        return SimpleNamespace(cid=PICTURE)

    def call(self, method, name=None):
        if method == 'getblockcount':
            return self.block_tip
        if method == 'getblockhash':
            self.assertEqual(name, self.block_tip - draw.BLOCK_CONFIRMATIONS + 1)
            return self.block_hash
        if method == 'listassetbalancesbyaddress':
            return {asset: to_amount(sats) for (address, asset), sats in self.ledger.items() if address == name and sats}
        return super().call(method, name)

    def wait(self, **duration):
        self.moment += timedelta(**duration)

    def adopt(self, user=None, word='hello'):
        quib = quibs.adopt(self.garden, user or self.anna, word)
        self.confirm()
        return quib

    def hatched(self, user=None):
        quib = self.adopt(user)
        game.act(self.garden, user or self.anna, 'hatch', {'utc_offset': 0})
        return quib

    def departed(self):
        quib = self.hatched()
        self.wait(days=10)
        game.visit(self.garden, self.anna)
        quib.refresh_from_db()
        self.assertEqual(quib.status, Quib.STATUS_LEFT)
        return quib

    def status(self, quib):
        quib.refresh_from_db()
        return quib.status

    def pet(self, user=None):
        return self.keeper(user or self.anna).pet


class AdoptTests(QuibTestCase):
    def test_the_same_offer_stays_until_it_is_paid(self):
        quib = quibs.offer(self.garden, self.anna)
        self.assertEqual((quib.status, quib.commitment), ('offered', draw.commitment(quib.secret, block=quib.draw_block)))
        self.assertEqual((quib.catalogue_version, quib.catalogue_hash), (2, art.catalogue_hash(2)))
        self.assertEqual((quib.asset, quib.traits, quibs.offer(self.garden, self.anna)), (None, {}, quib))
        self.adopt()
        self.assertEqual(self.status(quib), 'playing')
        self.refuses('already look after', quibs.offer, self.garden, self.anna)
        self.refuses('already look after', quibs.adopt, self.garden, self.anna, 'again')

    def test_confirmed_block_is_pinned_before_word_and_across_payment_retry(self):
        quib = quibs.offer(self.garden, self.anna)
        self.assertEqual(quib.draw_block, TEST_BLOCK)
        self.block_tip += 5
        self.block_hash = 'b' * 64
        again = quibs.offer(self.garden, self.anna)
        self.assertEqual((again.pk, again.draw_block, again.commitment), (quib.pk, TEST_BLOCK, quib.commitment))
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.adopt, self.garden, self.anna, 'first')
        done = self.adopt(word='second')
        record = self.stored[-1]['quibloom']
        self.assertEqual((done.draw_block, record['block'], done.word), (TEST_BLOCK, TEST_BLOCK, 'first'))
        self.assertTrue(draw.check_draw(record, done.asset)[0])

    def test_block_capture_is_on_the_garden_network(self):
        self.garden.network_mode = 'mainnet'
        def node(method, *args):
            self.assertEqual(get_current_network_mode(), 'mainnet')
            return TEST_BLOCK['tip_height'] if method == 'getblockcount' else TEST_BLOCK['hash']
        with patch('Quibloom.quibs.call', side_effect=node) as asked:
            fields = quibs.new_draw_fields(self.garden)
        self.assertEqual(fields['draw_block'], {**TEST_BLOCK, 'network': 'mainnet'})
        self.assertEqual(fields['commitment'], draw.commitment(fields['secret'], block=fields['draw_block']))
        self.assertEqual(asked.call_count, 2)

    def test_invalid_node_block_never_creates_an_offer(self):
        self.block_hash = 'bad'
        self.refuses('valid confirmed block', quibs.offer, self.garden, self.anna)
        self.assertFalse(Quib.objects.exists())
        self.assertEqual(self.payers, [])
        self.block_hash = TEST_BLOCK['hash']
        self.block_tip = 3
        self.refuses('confirmed block', quibs.offer, self.garden, self.anna)
        self.assertFalse(Quib.objects.exists())

    def test_offer_created_before_catalogue_expansion_stays_on_legacy_draw(self):
        offered = quibs.offer(self.garden, self.anna)
        # This is the value assigned to all pre-existing rows by migration 0011.
        Quib.objects.filter(pk=offered.pk).update(catalogue_version=1, draw_block={}, commitment=draw.commitment(offered.secret))
        again = quibs.offer(self.garden, self.anna)
        self.assertEqual((again.pk, again.secret, again.catalogue_version), (offered.pk, offered.secret, 1))
        done = self.adopt(word='legacy')
        record = self.stored[-1]['quibloom']
        self.assertEqual((done.pk, done.catalogue_version, record['catalogue_hash']),
                         (offered.pk, 1, art.catalogue_hash(1)))
        self.assertEqual((done.rarity, done.traits), draw.draw(done.secret, done.word, done.asset,
                         record['chances'], record['draw']['turn'], version=1))
        self.assertTrue(draw.check_draw(record, done.asset)[0])
        self.assertNotIn('trait_stats', record)
        self.assertEqual(self.pictures[0], art.picture(done.traits, done.traits['kind'], render_version=1))

    def test_a_legacy_draw_fixed_but_not_published_is_retried_without_redrawing(self):
        offered = quibs.offer(self.garden, self.anna)
        Quib.objects.filter(pk=offered.pk).update(catalogue_version=1, draw_block={}, commitment=draw.commitment(offered.secret))
        with patch('Quibloom.quibs.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('IPFS', quibs.adopt, self.garden, self.anna, 'fixed')
        before = quibs.offer(self.garden, self.anna)
        self.assertEqual((before.pk, before.catalogue_version, before.word), (offered.pk, 1, 'fixed'))
        self.assertTrue(before.asset and before.traits)
        self.assertFalse(before.metadata_cid)
        done = self.adopt(word='new word')
        record = self.stored[-1]['quibloom']
        self.assertEqual((done.asset, done.traits, done.word, done.catalogue_version),
                         (before.asset, before.traits, before.word, 1))
        self.assertEqual(record['catalogue_hash'], art.catalogue_hash(1))
        self.assertTrue(draw.check_draw(record, done.asset)[0])

    def test_the_cost_is_shown_first(self):
        self.assertEqual(quibs.cost(self.garden, self.anna), {
            'issue': 5, 'fee': FEE * 5 / 4, 'reserve': quibs.BURN_RESERVE, 'moved': 0,
            'total': 5 + FEE * 5 / 4 + quibs.BURN_RESERVE, 'wallet': 20, 'enough': True,
        })
        self.assertFalse(quibs.cost(self.garden, self.ben)['enough'])
        self.assertEqual(self.payers, [])

    def test_paying_makes_the_asset_and_gives_an_egg(self):
        quib = self.adopt(word='  hello   there ')
        self.assertEqual((quib.status, quib.word, self.payers), ('playing', 'hello there', ['anna']))
        self.assertEqual(quib.asset, f'PRACTICE#QUIB-{quib.commitment[:8].upper()}')
        self.assertEqual((self.held('vault1', quib.asset), self.held('treasury', 'PRACTICE!')), (1, 1))
        self.assertEqual((self.held('anna', EVR), self.held('vault1', EVR)), (20 - COST, quibs.BURN_RESERVE))
        self.assertEqual(self.pet()['stage'], EGG)
        self.assertEqual(self.keeper(self.anna).next_baby, quib.traits['kind'])
        self.assertIsNotNone(quib.moves.get().settled_at)
        action = quib.moves.get().action
        for secret in (quib.secret, *filter(None, quib.traits.values())):
            self.assertNotIn(secret, f'{action.summary} {action.details}')

    def test_the_metadata_follows_the_spec_and_repeats_the_draw(self):
        quib = self.adopt()
        metadata = json.loads(json.dumps(self.stored[-1]))
        read = read_asset_metadata(metadata, quib.asset)
        self.assertEqual((read.problems, set(read.extra)), ((), {'quibloom', 'evrmore_asset'}))
        self.assertEqual(metadata['evrmore_asset']['type'], 'Unique asset')
        self.assertEqual(read.image_cid, PICTURE)
        self.assertTrue(read.icon_data_uri)
        self.assertTrue(self.pictures[0].startswith(b'\x89PNG'))
        record = metadata['quibloom']
        self.assertEqual(record['trait_stat_rule'], trait_stats.RULE)
        self.assertEqual(record['trait_stats'], trait_stats.profile(quib.traits, version=2))
        ok, findings = draw.check_draw(record, quib.asset)
        self.assertTrue(ok, findings)

    def test_no_two_quibs_look_the_same(self):
        first, real = self.adopt(), draw.draw

        def same_at_first(secret, word, asset, chances, turn=0, *, version=art.CATALOGUE_VERSION, block=None):
            return (first.rarity, first.traits) if turn == 0 else real(secret, word, asset, chances, turn, version=version, block=block)
        self.add('ben', EVR, to_sats(6))
        with patch('Quibloom.draw.draw', same_at_first):
            second = self.adopt(self.ben)
            self.assertEqual(self.stored[-1]['quibloom']['draw']['turn'], 1)
        self.assertNotEqual(first.looks_key, second.looks_key)

    def test_a_refused_payment_keeps_the_draw(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.adopt, self.garden, self.anna, 'first')
        quib = quibs.offer(self.garden, self.anna)
        before = quib.asset, quib.traits, quib.word, quib.metadata_cid, quib.vault
        self.assertEqual((quib.status, quib.word, self.held('anna', EVR)), ('offered', 'first', 20))
        self.assertTrue(game.state(self.garden, self.anna)['needs_quib'])
        self.adopt(word='second')
        quib.refresh_from_db()
        self.assertEqual((quib.asset, quib.traits, quib.word, quib.metadata_cid, quib.vault), before)
        self.assertEqual((len(self.pictures), quib.moves.count()), (1, 2))

    def test_a_lost_answer_gives_the_egg_later(self):
        self.answers = [BroadcastUncertain('lost')]
        quib = quibs.adopt(self.garden, self.anna, 'x')
        self.assertEqual(quib.status, 'making')
        self.refuses('still on its way', quibs.adopt, self.garden, self.anna, 'x')
        ChainAction.objects.update(status=ChainAction.STATUS_SENT)
        quibs.settle(user=self.ben)
        self.assertEqual(self.status(quib), 'making')
        quibs.settle(self.garden, self.anna)
        self.assertEqual(self.status(quib), 'playing')

    def test_a_payment_that_fails_after_all_takes_the_egg_back(self):
        quib = quibs.adopt(self.garden, self.anna, 'x')
        for _again in range(2):
            fail_action(quib.moves.get().action, 'lost')
            self.assertEqual(self.status(quib), 'offered')
            self.assertEqual(self.pet()['stage'], EGG)

    def test_a_draw_that_cannot_be_repeated_is_not_made_or_drawn_again(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.adopt, self.garden, self.anna, 'x')
        Quib.objects.update(metadata_cid='', rarity=0, traits={'kind': 'gone'})
        with self.assertLogs('Quibloom.quibs', 'ERROR'):
            self.refuses('older version', quibs.adopt, self.garden, self.anna, 'x')
        self.assertEqual((self.payers, Quib.objects.get().traits), ([], {'kind': 'gone'}))

    def test_too_little_evr_and_no_file_storage(self):
        self.refuses('You need 5.05 EVR', quibs.adopt, self.garden, self.ben, 'x')
        with patch('Quibloom.quibs.KuboAPIUploader.upload_bytes', side_effect=httpx.ConnectError('off')):
            self.refuses('Nothing was paid', quibs.adopt, self.garden, self.anna, 'x')
        self.assertEqual((self.payers, self.status(quibs.offer(self.garden, self.anna))), ([], 'offered'))

    def test_others_were_ahead_with_the_owner_token(self):
        self.answers = [AHEAD, AHEAD, AHEAD]
        self.assertEqual(self.adopt().status, 'playing')
        self.assertEqual(self.payers, ['anna'])

    def test_paying_twice_at_once_makes_one(self):
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                quibs.adopt(self.garden, self.anna, 'x')
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow):
            self.refuses('already being made', quibs.adopt, self.garden, self.anna, 'x')
        self.assertEqual((self.payers, Quib.objects.count()), (['anna'], 1))


class BurnTests(QuibTestCase):
    def test_a_quib_that_left_is_burned_once_with_its_proof(self):
        quib = self.departed()
        self.payers.clear()
        self.assertEqual(quibs.burn_departed(self.garden), 1)
        self.assertEqual((self.held('burn', quib.asset), self.held('vault1', quib.asset), self.payers), (1, 0, ['vault1']))
        # What the fee left of the reserve is the player's again.
        self.assertEqual((self.held('anna', EVR), self.held('vault1', EVR)), (20 - 5 - 2 * FEE, 0))
        *_rest, message, _expires = list(self.signed.values())[-1].moves[0]
        self.assertEqual(message, CID)
        self.assertEqual((quibs.burn_departed(), quibs.burn_departed(self.garden)), (0, 0))
        quibs.settle()
        self.assertEqual(self.status(quib), 'left')
        self.confirm()
        quibs.settle()
        self.assertEqual((self.status(quib), quib.burn_proof_cid), ('burned', CID))
        self.assertEqual(quib.burn_proof, self.stored[-1])
        self.assertTrue(proof.check_leaving(quib.burn_proof)[0])
        self.assertEqual(quibs.burn_departed(), 0)

    def test_burning_twice_at_once_burns_once(self):
        self.departed()
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                self.assertEqual(quibs.burn_departed(), 1)
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow):
            self.assertEqual(quibs.burn_departed(), 0)
        self.assertEqual(QuibMove.objects.filter(kind='burn').count(), 1)

    def test_nothing_is_burned_that_did_not_leave(self):
        quib = self.hatched()
        self.wait(hours=20)
        quibs.visit_absent(self.garden)
        self.assertEqual((self.status(quib), quibs.burn_departed()), ('playing', 0))
        # Even when the database says that it left.
        with coin.transaction.atomic():
            entry = proof.seal_care(game.locked_keeper(self.garden, self.anna))
        Quib.objects.filter(pk=quib.pk).update(status='left', left_entry=entry)
        with self.assertLogs('Quibloom.quibs', 'WARNING'):
            self.assertEqual(quibs.burn_departed(), 0)
        self.assertEqual(self.held('vault1', quib.asset), 1)

    def test_a_player_who_stays_away_loses_the_quib(self):
        quib = self.hatched()
        self.wait(days=10)
        out = StringIO()
        call_command('refresh_quibloom', stdout=out)
        self.assertIn('1 quibs that left', out.getvalue())
        self.assertEqual((self.status(quib), self.held('burn', quib.asset), self.pet()['stage']), ('left', 1, GONE))

    def test_burning_waits_for_the_fee_and_for_file_storage(self):
        quib = self.departed()
        reserve = self.ledger['vault1', EVR]
        # Less than the fee, and nobody else pays for it.
        self.ledger['pot1', EVR] = to_sats(5)
        for too_little in (0, to_sats(FEE) - 1):
            self.ledger['vault1', EVR] = too_little
            with self.assertLogs('Quibloom.quibs', 'WARNING'):
                self.assertEqual(quibs.burn_departed(), 0)
        self.assertEqual((self.held('anna', EVR), self.held('pot1', EVR)), (20 - COST, 5))
        self.ledger['vault1', EVR] = reserve
        with patch('Quibloom.quibs.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.assertEqual(quibs.burn_departed(), 0)
        self.answers = [TransactionRejected('no')]
        self.assertEqual(quibs.burn_departed(), 0)
        self.assertEqual((self.status(quib), self.held('vault1', quib.asset)), ('left', 1))
        self.assertEqual(quibs.burn_departed(), 1)

    def test_absent_players_come_longest_unseen_first(self):
        self.hatched()
        self.add('ben', EVR, to_sats(6))
        self.wait(hours=1)
        self.hatched(self.ben)
        seen = []
        with patch('Quibloom.quibs.game.visit', side_effect=lambda garden, user: seen.append(user)):
            quibs.visit_absent(self.garden, limit=1)
            quibs.visit_absent(self.garden)
        self.assertEqual(seen, [self.anna, self.anna, self.ben])

    def test_the_limit(self):
        self.departed()
        self.add('ben', EVR, to_sats(6))
        self.hatched(self.ben)
        self.wait(days=10)
        quibs.visit_absent(self.garden)
        self.assertEqual([quibs.burn_departed(limit=1) for _ in range(3)], [1, 1, 0])

    def test_a_new_quib_after_one_left(self):
        old = self.departed()
        new = self.adopt()
        self.assertEqual((self.status(new), self.pet()['stage']), ('playing', EGG))
        self.assertEqual((quibs.burn_departed(), self.status(new), self.held('burn', old.asset)), (1, 'playing', 1))


class MoveTests(QuibTestCase):
    def test_time_stands_still_in_a_wallet(self):
        quib = self.hatched()
        self.wait(hours=5)
        self.payers.clear()
        quibs.take_out(self.garden, self.anna)
        before = self.earned(self.anna)
        self.assertEqual((self.status(quib), self.held('anna', quib.asset), self.payers), ('out', 1, ['vault1']))
        self.assertEqual((self.held('anna', EVR), self.held('vault1', EVR)), (20 - 5 - 2 * FEE, 0))
        self.assertEqual((quib.pet['stage'], self.pet()['stage']), (1, EGG))
        self.confirm()
        self.wait(days=30)
        quibs.visit_absent(self.garden)
        self.assertEqual((self.status(quib), quibs.burn_departed(), self.earned(self.anna)), ('out', 0, before))
        self.assertEqual(quibs.movable(self.garden, self.anna), [quib])
        food = quib.pet['food']
        quibs.bring_in(self.garden, self.anna, quib.asset)
        self.assertEqual((self.status(quib), self.pet()['food'], self.held('vault1', quib.asset)), ('playing', food, 1))
        self.assertEqual(self.held('vault1', EVR), quibs.BURN_RESERVE)
        self.assertEqual(self.pet()['last_time'], self.moment.timestamp())
        self.assertEqual(quibs.movable(self.garden, self.anna), [])

    def test_the_new_owner_plays_with_it(self):
        quib = self.hatched()
        quibs.take_out(self.garden, self.anna)
        self.confirm()
        self.add('anna', quib.asset, -to_sats(1))
        self.add('ben', quib.asset, to_sats(1))
        self.refuses('not in your wallet', quibs.bring_in, self.garden, self.anna, quib.asset)
        # An offer that nobody paid for is no reason to refuse.
        self.answers = [TransactionRejected('no')]
        self.add('ben', EVR, to_sats(6))
        self.refuses('did not accept', quibs.adopt, self.garden, self.ben, 'x')
        quibs.bring_in(self.garden, self.ben, quib.asset)
        quib.refresh_from_db()
        self.assertEqual((quib.status, quib.keeper.user), ('playing', self.ben))
        # What was drawn for that offer waits, so that nobody gets another draw this way.
        self.assertEqual(list(Quib.objects.exclude(pk=quib.pk).values_list('status', 'word')), [('next', 'x')])
        self.confirm()
        # And can lose it.
        self.wait(days=10)
        quibs.visit_absent(self.garden)
        self.assertEqual((quibs.burn_departed(), self.held('burn', quib.asset)), (1, 1))
        # What is left of the reserve goes to the one who set it aside.
        self.assertEqual((self.held('anna', EVR), self.held('ben', EVR)), (20 - 5 - 2 * FEE, 7 - 2 * FEE))

    def test_what_cannot_be_moved(self):
        self.refuses('no quib in this game', quibs.take_out, self.garden, self.anna)
        self.refuses('not a quib', quibs.bring_in, self.garden, self.anna, 'APPLES')
        quib = quibs.adopt(self.garden, self.anna, 'x')
        self.refuses('still on its way', quibs.take_out, self.garden, self.anna)
        self.confirm()
        quibs.take_out(self.garden, self.anna)
        self.refuses('still on its way', quibs.offer, self.garden, self.anna)
        self.refuses('still on its way', quibs.bring_in, self.garden, self.anna, quib.asset)
        self.confirm()
        self.adopt()
        self.refuses('only have one', quibs.bring_in, self.garden, self.anna, quib.asset)

    def test_a_quib_that_left_cannot_be_taken_out(self):
        quib = self.hatched()
        self.wait(days=10)
        self.refuses('no quib in this game', quibs.take_out, self.garden, self.anna)
        self.assertEqual(self.status(quib), 'left')

    def test_failed_moves_are_taken_back(self):
        quib = self.hatched()
        self.wait(hours=5)
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.take_out, self.garden, self.anna)
        self.assertEqual((self.status(quib), self.pet()['stage']), ('playing', 1))
        quibs.take_out(self.garden, self.anna)
        self.confirm()
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.bring_in, self.garden, self.anna, quib.asset)
        self.assertEqual((self.status(quib), self.pet()['stage']), ('out', EGG))
        self.answers = [BroadcastUncertain('lost')]
        quibs.bring_in(self.garden, self.anna, quib.asset)
        self.assertEqual(self.status(quib), 'out')
        ChainAction.objects.filter(kind='quibloom_bring_in').exclude(status='failed').update(status='sent')
        quibs.settle()
        self.assertEqual(self.status(quib), 'playing')
        fail_action(quib.moves.last().action, 'lost')
        self.assertEqual((self.status(quib), quib.pet['stage'], self.pet()['stage']), ('out', 1, EGG))

    def test_the_care_around_a_stay_in_a_wallet_is_proved(self):
        self.garden = self.create(
            title='Small', coin_choice='existing', coin='APPLES', deposit='900', options={'min_collect': '1'},
        )
        self.hatched()
        self.wait(hours=6)
        quib = quibs.take_out(self.garden, self.anna)
        self.confirm()
        self.wait(days=3)
        quibs.bring_in(self.garden, self.anna, quib.asset)
        self.confirm()
        self.wait(hours=5)
        payout = coin.collect(self.garden, self.anna)
        ok, findings = proof.check_proof(json.loads(json.dumps(payout.proof)))
        self.assertTrue(ok, findings)
        self.assertEqual([entry['data']['quib'] for entry in payout.proof['entries']], [quib.asset] * 2)

    def test_the_wallet_pays_when_fees_rose(self):
        quib = self.hatched()
        self.ledger['vault1', EVR] = to_sats(FEE) - 1
        self.payers.clear()
        before = self.held('anna', EVR)
        quibs.take_out(self.garden, self.anna)
        self.assertEqual((self.status(quib), self.payers), ('out', ['anna']))
        self.assertEqual((self.held('anna', EVR), self.held('vault1', EVR)), (before - to_amount(1), 0))

    def test_the_stats_go_with_it(self):
        quib = self.hatched()
        self.wait(hours=3)
        game.act(self.garden, self.anna, 'feed', {'kind': 'sun'})
        self.wait(hours=2)
        real, during = self.store, []

        def slow_store(document):
            # The player goes on looking while the record is saved.
            self.wait(seconds=20)
            game.visit(self.garden, self.anna)
            during.append(True)
            return real(document)
        with patch('Quibloom.quibs.store_asset_metadata', slow_store):
            quibs.take_out(self.garden, self.anna)
        quib.refresh_from_db()
        *_rest, message, _expires = list(self.signed.values())[-1].moves[0]
        self.assertEqual((message, quib.saved_cid, quib.saved, during), (CID, CID, self.stored[-1], [True]))
        record = json.loads(json.dumps(self.stored[-1]))
        self.assertEqual((record['age_hours'], record['sun_fed'], record['pet']['last_time']), (5, 1, record['taken_out']))
        self.assertTrue(proof.check_stats(record, quib)[0])
        self.confirm()
        self.wait(days=30)
        self.add('anna', quib.asset, -to_sats(1))
        self.add('ben', quib.asset, to_sats(1))
        left = quib.paid_until - record['taken_out']
        quibs.bring_in(self.garden, self.ben, quib.asset)
        quib.refresh_from_db()
        pet = self.pet(self.ben)
        same = [key for key in record['pet'] if key != 'last_time']
        self.assertEqual([pet[key] for key in same], [record['pet'][key] for key in same])
        self.assertAlmostEqual(quib.paid_until - self.moment.timestamp(), left, 3)
        # When bringing it in fails after all, it is in the wallet just as the record says.
        self.wait(hours=2)
        game.visit(self.garden, self.ben)
        fail_action(quib.moves.last().action, 'lost')
        quib.refresh_from_db()
        self.assertEqual((quib.status, proof.check_stats(record, quib)[0]), ('out', True))

    def test_stats_that_cannot_be_kept_or_changed_stop_the_move(self):
        quib = self.hatched()
        self.wait(hours=3)
        with patch('Quibloom.quibs.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('still in the game', quibs.take_out, self.garden, self.anna)
        self.before_evr()
        self.earn(self.anna, 100)
        for meanwhile in (
            lambda: game.act(self.garden, self.anna, 'feed', {'kind': 'sun'}),
            lambda: upkeep.pay_from_earned(self.garden, self.anna, 'day', 1),
        ):
            def store(document):
                self.wait(seconds=1)
                meanwhile()
                return CID
            with patch('Quibloom.quibs.store_asset_metadata', store):
                self.refuses('in the meantime', quibs.take_out, self.garden, self.anna)
        self.assertEqual((self.status(quib), self.payers, quib.saved), ('playing', ['anna'], {}))
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.take_out, self.garden, self.anna)
        self.assertEqual((self.status(quib), quib.saved, quib.saved_cid), ('playing', {}, ''))

    def test_not_while_it_is_about_to_leave(self):
        quib = self.hatched()
        self.wait(hours=20)
        self.refuses('needs are empty', quibs.take_out, self.garden, self.anna)

        def store(document):
            self.wait(hours=15)
            return CID
        keeper = self.keeper(self.anna)
        Keeper.objects.filter(pk=keeper.pk).update(pet={**keeper.pet, 'food': 100, 'rest': 100, 'joy': 100, 'clean': 100})
        Keeper.objects.filter(pk=keeper.pk).update(care_from=self.keeper(self.anna).pet, care_log=[])
        # It begins while the record is being saved.
        with patch('Quibloom.quibs.store_asset_metadata', store):
            self.refuses('about to leave', quibs.take_out, self.garden, self.anna)
        self.assertEqual((self.status(quib), self.held('vault1', quib.asset)), ('playing', 1))


class UpkeepTests(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.give(self.anna, 1000)
        self.quib = self.hatched()
        self.payers.clear()

    def pay(self, period='week', count=1):
        return quibs.pay_upkeep(self.garden, self.anna, period, count)

    def cared_for(self, days):
        """Days go by, and all needs of the pet are full at the end of each."""
        for _day in range(days):
            self.wait(days=1)
            pet = {**self.pet(), 'food': 100, 'rest': 100, 'joy': 100, 'clean': 100, 'last_time': self.moment.timestamp()}
            Keeper.objects.filter(pk=self.keeper(self.anna).pk).update(pet=pet, care_from=pet, care_log=[])

    def days(self):
        self.quib.refresh_from_db()
        return round((self.quib.paid_until - self.moment.timestamp()) / DAY, 6)

    def test_paying_from_the_wallet(self):
        fund, evr = self.held('pot1'), self.held('anna', EVR)
        payment = self.pay('week', 2)
        price = Decimal('1.2')
        self.assertEqual((payment.amount, payment.coin_amount, payment.quib, payment.entry), (price, 120, self.quib, None))
        self.assertIsNotNone(payment.settled_at)
        # A quarter of the coin is destroyed (upkeep_burn_percent), with its statement of the money record in the transfer.
        self.assertEqual((self.held('upkeep1', EVR), self.held('anna'), self.held('pot1'), self.held('burn')), (price, 880, fund + 90, 30))
        self.assertEqual(payment.coin_burned, 30)
        line = LedgerEntry.objects.get(kind='burn')
        self.assertEqual((line.coin, line.amount, line.action, line.place), (self.garden.coin, 30, payment.action, f'quibloom:{self.garden.pk}'))
        self.assertIn('"rule":"upkeep_burn_percent"', line.statement)
        self.assertEqual((self.payers, evr - self.held('anna', EVR), self.days()), (['anna'], price + FEE, 17))
        self.assertEqual(self.quib.upkeep_log[-1][1:], ['paid', 14 * DAY, 'week', 2, '1.2', payment.action.txid, '120'])
        quibs.settle()
        self.assertEqual(self.days(), 17)
        self.confirm()
        stats = coin.garden_stats(self.garden)
        self.assertEqual((stats['upkeep'], stats['upkeep_held']), (price, price))

    def test_a_game_from_before_it_was_in_evr(self):
        self.before_evr()
        fund, evr = self.held('pot1'), self.held('anna', EVR)
        self.assertEqual(self.pay('week', 2).amount, 120)
        self.assertEqual((self.held('anna'), self.held('pot1') - fund, self.held('upkeep1', EVR)), (880, 120, 0))
        self.assertEqual((evr - self.held('anna', EVR), self.days()), (FEE, 17))
        self.confirm()
        stats = coin.garden_stats(self.garden)
        self.assertEqual((stats['upkeep'], stats['upkeep_held']), (120, 0))

    def test_what_cannot_be_paid(self):
        self.refuses('for how long', self.pay, 'hour')
        self.refuses('from 1 to 12', self.pay, 'day', 13)
        self.refuses('2 years', self.pay, 'year', 2)
        self.refuses('This costs 24 test EVR, and you have', self.pay, 'year')
        self.refuses('no quib here', quibs.pay_upkeep, self.garden, self.ben, 'day', 1)
        self.ledger['anna', SPARK] = to_sats(59)
        self.refuses('This costs 60 Spark, and you have 59', self.pay)
        self.ledger['anna', EVR] = 0
        self.refuses('and you have 0', self.pay)
        self.assertEqual((self.payers, Upkeep.objects.count()), ([], 0))

    def test_a_refused_and_a_lost_payment(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', self.pay)
        self.assertEqual((self.days(), self.held('anna')), (3, 1000))
        self.answers = [BroadcastUncertain('lost')]
        payment = self.pay()
        self.assertEqual((payment.settled_at, self.days()), (None, 3))
        self.refuses('payment is still on its way', self.pay)
        self.refuses('payment is still on its way', quibs.take_out, self.garden, self.anna)
        ChainAction.objects.filter(pk=payment.action_id).update(status='sent')
        quibs.settle(self.garden, self.anna)
        self.assertEqual(self.days(), 10)
        for _again in range(2):
            fail_action(Upkeep.objects.get(pk=payment.pk).action, 'lost')
            self.assertEqual((self.days(), len(self.quib.upkeep_log)), (3, 1))

    def test_unpaid_for_too_long(self):
        self.cared_for(5)
        self.assertEqual((quibs.leave_unpaid_quibs(self.garden), self.days()), (0, -2))
        self.refuses('upkeep is not paid', quibs.take_out, self.garden, self.anna)
        self.cared_for(1)
        with patch('Quibloom.quibs.balance', side_effect=NodeUnavailable('no answer')):
            with self.assertLogs('Quibloom.quibs', 'WARNING'):
                self.assertEqual(quibs.leave_unpaid_quibs(), 0)
        # Nobody could pay, so it got another day.
        self.assertEqual((self.quib_again().upkeep_log[-1][1:], quibs.leave_unpaid_quibs()), (['held', DAY], 0))
        self.cared_for(1)
        coin.set_paused(self.garden, True)
        self.assertEqual(quibs.leave_unpaid_quibs(), 0)
        coin.set_paused(self.garden, False)
        call_command('refresh_quibloom', stdout=StringIO())
        self.assertEqual((self.status(self.quib), self.quib.left_reason, self.pet()['stage']), ('left', 'unpaid', GONE))
        self.assertEqual((quibs.leave_unpaid_quibs(), self.held('burn', self.quib.asset)), (0, 1))
        ok, findings = proof.check_leaving(json.loads(json.dumps(self.quib.burn_proof)))
        self.assertTrue(ok, findings)

    def quib_again(self):
        return Quib.objects.get(pk=self.quib.pk)

    @override_settings(CHAIN_BROADCAST_PAUSED=True)
    def test_none_leaves_while_nothing_can_be_sent(self):
        self.cared_for(6)
        with self.assertLogs('Quibloom.quibs', 'WARNING'):
            self.assertEqual((quibs.leave_unpaid_quibs(), self.quib_again().status), (0, 'playing'))
        self.assertEqual(self.quib_again().upkeep_log[-1][1:], ['held', DAY])

    def test_paying_late_and_a_payment_on_its_way(self):
        self.cared_for(6)
        self.answers = [BroadcastUncertain('lost')]
        payment = self.pay('day', 2)
        self.assertEqual((quibs.leave_unpaid_quibs(), self.days()), (0, -3))
        ChainAction.objects.filter(pk=payment.action_id).update(status='confirmed')
        quibs.settle()
        self.assertEqual((quibs.leave_unpaid_quibs(), self.days()), (0, -1))
        self.pay('day', 2)
        self.confirm()
        self.assertEqual((self.days(), quibs.take_out(self.garden, self.anna)), (1, self.quib))

    def test_it_stays_while_the_fund_owes_the_player(self):
        fund, self.ledger['pot1', SPARK] = self.ledger['pot1', SPARK], to_sats(20)
        self.earn(self.anna, 30)
        self.cared_for(6)
        self.assertEqual((quibs.leave_unpaid_quibs(), self.days()), (0, -2))
        self.assertEqual(self.quib.upkeep_log[-1][1:], ['held', DAY])
        self.assertEqual((quibs.leave_unpaid_quibs(), self.days()), (0, -2))
        self.cared_for(1)
        # It could be paid now.
        self.ledger['pot1', SPARK] = fund
        self.assertEqual((quibs.leave_unpaid_quibs(), self.status(self.quib)), (1, 'left'))

    def test_paying_from_earned_coins_while_collecting(self):
        self.before_evr()
        self.earn(self.anna, 25)
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                upkeep.pay_from_earned(self.garden, self.anna, 'day', 1)
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow):
            self.refuses('just used for upkeep', coin.collect, self.garden, self.anna)
        self.assertEqual((self.earned(self.anna), self.held('anna')), (15, 1000))
        payout = coin.collect(self.garden, self.anna)
        self.assertEqual((payout.amount, payout.entries.count(), self.held('anna')), (15, 2, 1015))
        # Taken back, and paid from what one payout left over.
        fail_action(payout.action, 'lost')
        self.assertEqual((self.earned(self.anna), self.open_entries(self.anna)), (15, 2))

    def test_games_from_before_have_no_upkeep(self):
        old = {key: value for key, value in options.to_json(options.defaults()).items() if 'upkeep' not in key}
        type(self.garden).objects.filter(pk=self.garden.pk).update(options=old)
        self.garden = type(self.garden).objects.get(pk=self.garden.pk)
        self.add('ben', EVR, to_sats(6))
        quib = self.hatched(self.ben)
        self.assertEqual((quib.upkeep_log, quibs.leave_unpaid_quibs(self.garden)), ([], 0))
        self.refuses('needs upkeep', quibs.pay_upkeep, self.garden, self.ben, 'day', 1)
        self.assertIsNone(quibs.take_out(self.garden, self.ben).saved['upkeep'])
