"""Quibs as assets: paid for, burned, taken out and brought in. The network is replaced by a small ledger."""
import json
from datetime import timedelta
from io import StringIO
from itertools import count
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.core.management import call_command

from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import StorageUnavailable
from Practice.actions import fail_action
from Practice.chain import EVR, AtomicTransaction, to_amount, to_sats
from Practice.models import ChainAction
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import coin, draw, game, proof, quibs
from .care import EGG, GONE
from .models import Quib, QuibMove
from .test_coin import AHEAD, CID, FEE, CoinTestCase
from .test_game import NOON

COST = 5 + FEE + quibs.BURN_RESERVE
PICTURE = 'QmPictureJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPb'


class QuibTestCase(CoinTestCase):
    def setUp(self):
        super().setUp()
        self.moment = NOON
        self.pictures = []
        self.vaults = count(1)
        for target, stand_in in {
            'Quibloom.game.timezone.now': lambda: self.moment,
            'Quibloom.quibs.spendable_outputs': self.outputs,
            'Quibloom.quibs.balance': self.held,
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

    def upload(self, content, **options):
        self.pictures.append(content)
        return SimpleNamespace(cid=PICTURE)

    def call(self, method, name):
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
        self.assertEqual((quib.status, quib.commitment), ('offered', draw.commitment(quib.secret)))
        self.assertEqual((quib.asset, quib.traits, quibs.offer(self.garden, self.anna)), (None, {}, quib))
        self.adopt()
        self.assertEqual(self.status(quib), 'playing')
        self.refuses('already look after', quibs.offer, self.garden, self.anna)
        self.refuses('already look after', quibs.adopt, self.garden, self.anna, 'again')

    def test_the_cost_is_shown_first(self):
        self.assertEqual(quibs.cost(self.garden, self.anna), {
            'issue': 5, 'fee': FEE * 5 / 4, 'reserve': quibs.BURN_RESERVE,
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
        self.assertEqual((read.problems, set(read.extra)), ((), {'quibloom'}))
        self.assertEqual(read.image_cid, PICTURE)
        self.assertTrue(read.icon_data_uri)
        self.assertTrue(self.pictures[0].startswith(b'\x89PNG'))
        ok, findings = draw.check_draw(metadata['quibloom'], quib.asset)
        self.assertTrue(ok, findings)

    def test_no_two_quibs_look_the_same(self):
        first, real = self.adopt(), draw.draw

        def same_at_first(secret, word, asset, chances, turn=0):
            return (first.rarity, first.traits) if turn == 0 else real(secret, word, asset, chances, turn)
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
            with patch('Practice.chain.AtomicTransaction.build', build):
                quibs.adopt(self.garden, self.anna, 'x')
            return build(transaction)
        with patch('Practice.chain.AtomicTransaction.build', slow):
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
            with patch('Practice.chain.AtomicTransaction.build', build):
                self.assertEqual(quibs.burn_departed(), 1)
            return build(transaction)
        with patch('Practice.chain.AtomicTransaction.build', slow):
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
        self.assertEqual(Quib.objects.count(), 1)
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
        self.wait(days=10)
        other = self.create(title='Other', coin_choice='existing', coin='APPLES', deposit='5')
        self.refuses('not a quib', quibs.bring_in, other, self.anna, quib.asset)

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
            title='Small', coin_choice='existing', coin='APPLES', deposit='50', options={'min_collect': '1'},
        )
        self.hatched()
        self.wait(hours=10)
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
