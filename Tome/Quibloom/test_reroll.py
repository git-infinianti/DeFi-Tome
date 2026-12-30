"""Burning a quib for a new one. The network is a small ledger, as in test_quibs.py."""
from decimal import Decimal
from unittest.mock import patch

from Media.kubo_api import StorageUnavailable
from Practice.actions import fail_action
from Practice.chain import EVR, to_sats
from Practice.models import ChainAction
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import game, proof, quibs, rules
from .care import EGG
from .models import Garden, Keeper, Quib, QuibMove
from .test_coin import CID, FEE
from .test_quibs import QuibTestCase


class RerollTests(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.ledger['anna', EVR] = to_sats(50)
        self.old = self.hatched()
        self.wait(hours=1)

    def reroll(self, asset=None, word='again'):
        return quibs.reroll(self.garden, self.anna, asset or self.old.asset, word)

    def about_to_leave(self):
        keeper = self.keeper(self.anna)
        pet = {**keeper.pet, 'food': 0.0, 'clean': 0.0}
        Keeper.objects.filter(pk=keeper.pk).update(pet=pet, care_from=pet, care_log=[])

    def test_the_old_one_is_burned_and_the_new_one_made_in_one_transaction(self):
        before, sent = self.held('anna', EVR), len(self.signed)
        said = quibs.cost(self.garden, self.anna, self.old)
        self.assertEqual((said['reserve'], said['moved'], said['enough']), (0, quibs.BURN_RESERVE, True))
        new = self.reroll()
        self.assertEqual(len(self.signed), sent + 1)
        self.assertEqual((self.status(self.old), self.old.left_reason, self.status(new)), ('left', 'reroll', 'playing'))
        self.assertEqual((self.held('burn', self.old.asset), self.held(self.old.vault.address, self.old.asset)), (1, 0))
        self.assertEqual(self.held(new.vault.address, new.asset), 1)
        # What was set aside for the old one is there for the new one.
        self.assertEqual((self.held(self.old.vault.address, EVR), self.held(new.vault.address, EVR)), (0, quibs.BURN_RESERVE))
        self.assertEqual(before - self.held('anna', EVR), 5 + FEE)
        self.assertLessEqual(5 + FEE, said['total'])
        self.assertEqual(self.pet()['stage'], EGG)
        self.assertEqual((new.won_level, new.paid_until, new.word), (None, None, 'again'))
        self.confirm()
        quibs.settle(self.garden)
        self.assertEqual(self.status(self.old), 'burned')
        self.assertEqual((self.old.burn_proof_cid, self.old.burn_proof['replaced_by']), (CID, new.asset))
        game.act(self.garden, self.anna, 'hatch', {'utc_offset': 0})
        # And again with the new one.
        self.reroll(new.asset)
        self.assertEqual(self.status(new), 'left')

    def test_a_refusal_changes_nothing_and_keeps_the_draw(self):
        paid, form = self.old.paid_until, self.pet()['form']
        self.old.refresh_from_db()
        paid, before = self.old.paid_until, self.held('anna', EVR)
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', self.reroll)
        self.assertEqual((self.status(self.old), self.old.left_reason, self.old.left_at, self.old.burn_proof), ('playing', '', None, {}))
        self.assertEqual((self.pet()['form'], self.old.paid_until, self.held('anna', EVR)), (form, paid, before))
        old, kept = quibs.offer_reroll(self.garden, self.anna)
        self.assertEqual((old, kept.status, kept.word), (self.old, 'next', 'again'))
        self.assertEqual(self.reroll(word='another').traits, kept.traits)

    def test_one_that_never_happened_is_taken_back_later(self):
        new = self.reroll()
        game.act(self.garden, self.anna, 'hatch', {'utc_offset': 0})
        self.wait(hours=2)
        food = self.old.keeper.pet['food']
        fail_action(ChainAction.objects.get(kind='quibloom_reroll'), 'lost')
        self.assertEqual((self.status(self.old), self.status(new)), ('playing', 'next'))
        self.assertGreater(food, 0)
        self.assertEqual(game.current_quib(self.keeper(self.anna)), self.old)
        self.assertEqual(self.pet()['stage'], 1)
        self.assertEqual(quibs.burn_departed(self.garden), 0)

    def test_an_unknown_outcome_waits(self):
        self.answers = [BroadcastUncertain('gone')]
        new = self.reroll()
        self.assertEqual((self.status(self.old), self.status(new)), ('left', 'making'))
        self.assertEqual(quibs.burn_departed(self.garden), 0)
        self.refuses('still on its way', quibs.offer_reroll, self.garden, self.anna)
        fail_action(ChainAction.objects.get(kind='quibloom_reroll'), 'lost')
        self.assertEqual((self.status(self.old), self.status(new)), ('playing', 'next'))

    def test_one_that_is_about_to_leave_can_be_burned(self):
        self.about_to_leave()
        self.refuses('about to leave', quibs.take_out, self.garden, self.anna)
        new = self.reroll()
        self.assertEqual((self.status(self.old), self.status(new)), ('left', 'playing'))

    def test_what_cannot_be_burned(self):
        self.refuses('not the quib that you play with', self.reroll, 'PRACTICE#QUIB-OTHER')
        self.refuses('no quib in this game', quibs.reroll, self.garden, self.ben, self.old.asset)
        new = self.reroll()
        self.refuses('still on its way', self.reroll, new.asset)
        self.confirm()
        self.refuses('not hatched yet', self.reroll, new.asset)
        Garden.objects.filter(pk=self.garden.pk).update(status=Garden.STATUS_PAUSED)
        self.garden.refresh_from_db()
        self.refuses('', self.reroll, new.asset)
        self.assertEqual(self.status(new), 'playing')

    def test_nothing_is_drawn_without_the_money_or_the_storage(self):
        self.ledger['anna', EVR] = to_sats(5)
        self.refuses('You need up to', self.reroll)
        self.assertIsNone(quibs.offer_reroll(self.garden, self.anna)[1].asset)
        self.ledger['anna', EVR] = to_sats(20)
        real = self.store

        def only_metadata(document):
            if 'reason' in document:
                raise StorageUnavailable('off')
            return real(document)
        with patch('Quibloom.quibs.store_asset_metadata', only_metadata):
            self.refuses('Nothing was burned', self.reroll)
        self.assertEqual((self.status(self.old), self.held('anna', EVR)), ('playing', 20))

    def test_the_draw_waits_whatever_becomes_of_the_old_one(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', self.reroll)
        drawn = quibs.offer_reroll(self.garden, self.anna)[1]
        quibs.take_out(self.garden, self.anna)
        self.confirm()
        self.assertEqual((quibs.offer(self.garden, self.anna), self.status(drawn)), (drawn, 'offered'))
        quibs.bring_in(self.garden, self.anna, self.old.asset)
        self.confirm()
        self.assertEqual((self.status(drawn), quibs.offer_reroll(self.garden, self.anna)[1]), ('next', drawn))

    def test_it_brings_nothing_but_a_quib(self):
        """No second starter bag or gift, and what was earned today still counts."""
        self.wait(hours=2)
        game.act(self.garden, self.anna, 'feed', {'kind': 'sun'})
        game.visit(self.garden, self.anna)
        Keeper.objects.filter(pk=self.keeper(self.anna).pk).update(play_day=self.moment.date(), play_today=150)
        bag, earned = self.keeper(self.anna).bag, game.earned(self.keeper(self.anna))
        used = proof.day_before(self.keeper(self.anna), self.moment.timestamp())
        self.reroll()
        game.act(self.garden, self.anna, 'hatch', {'utc_offset': 0})
        keeper = self.keeper(self.anna)
        self.assertEqual((keeper.bag, game.earned(keeper), keeper.play_today), (bag, earned, 150))
        self.assertGreaterEqual(keeper.earned_today, used[1])
        self.assertGreater(keeper.earned_today, 0)
        self.assertNotEqual(bag, rules.STARTER)
        self.wait(hours=1)
        game.visit(self.garden, self.anna)
        keeper = self.keeper(self.anna)
        # As when it is collected.
        proof.seal_care(keeper)
        ok, findings = proof.check_proof(proof.build_proof(keeper, game.earned(keeper), 'anna'))
        self.assertTrue(ok, findings)
        self.assertEqual(QuibMove.objects.filter(action__kind='quibloom_reroll').count(), 2)
        self.assertEqual(Quib.objects.filter(status='playing').count(), 1)
        self.assertGreater(Decimal(game.earned(keeper)), 0)
