"""Quibs that move between games, and swapping one for another. The network is a small ledger, as in test_quibs.py."""
from decimal import Decimal

from Practice.actions import fail_action
from Practice.chain import EVR, to_sats
from Practice.models import ChainAction

from . import game, proof, quibs, rewards
from .care import DAY
from .models import Garden, Keeper, QuibMove, Upkeep
from .test_coin import FEE
from .test_quibs import QuibTestCase

DAY_PRICE = Decimal('0.1')


class MovingTestCase(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.home, self.away = self.garden, self.create(title='Forest', new_name='LEAF', options={'grow_hours': '1'})
        self.ledger['anna', EVR] = to_sats(50)
        self.ledger['ben', EVR] = to_sats(50)

    def out(self, user=None):
        """A quib that was hatched at home and taken out."""
        self.garden = self.home
        quib = self.hatched(user)
        quibs.take_out(self.home, user or self.anna)
        self.confirm()
        quib.refresh_from_db()
        return quib

    def fail(self, kind):
        action = ChainAction.objects.filter(kind=kind).last()
        fail_action(action, 'lost')
        return action


class OtherGameTests(MovingTestCase):
    def test_a_quib_plays_in_another_game(self):
        quib = self.out()
        saved, luck = quib.saved, rewards.power_of(quib)
        self.wait(days=30)
        self.assertEqual(quibs.movable(self.away, self.anna), [quib])
        before = self.held('anna', EVR)
        quibs.bring_in(self.away, self.anna, quib.asset)
        quib.refresh_from_db()
        self.assertEqual((quib.garden, quib.home, quib.status), (self.away, self.home, 'playing'))
        self.assertEqual(before - self.held('anna', EVR), FEE + quibs.BURN_RESERVE + DAY_PRICE)
        self.assertEqual(self.held(self.away.upkeep_vault.address, EVR), DAY_PRICE)
        # It goes on from its stats, with the time that was paid on arrival.
        pet = game.visit(self.away, self.anna)[1]['pet']
        self.assertEqual((pet['food'], pet['form'], pet['guest']), (saved['pet']['food'], saved['pet']['form'], True))
        self.assertAlmostEqual(quib.paid_until - self.moment.timestamp(), DAY, delta=5)
        self.assertAlmostEqual(pet['paid_left'], DAY, delta=5)
        self.assertEqual(rewards.power_of(quib), luck)
        # It is nowhere else, and can still show its draw.
        self.assertTrue(game.visit(self.home, self.anna)[1]['needs_quib'])
        self.assertEqual(quibs._record_of(quib)['game'], self.home.title)
        self.assertEqual(quibs.movable(self.away, self.anna), [])

    def test_paid_time_waits_in_each_game(self):
        quib = self.out()
        left_at_home = quib.paid_until - self.moment.timestamp()
        quibs.bring_in(self.away, self.anna, quib.asset)
        self.confirm()
        self.wait(hours=2)
        quibs.take_out(self.away, self.anna)
        self.confirm()
        self.wait(days=40)
        paid = Upkeep.objects.count()
        quibs.bring_in(self.home, self.anna, quib.asset)
        quib.refresh_from_db()
        self.assertEqual(Upkeep.objects.count(), paid)
        self.assertAlmostEqual(quib.paid_until - self.moment.timestamp(), left_at_home, delta=5)
        self.confirm()
        quibs.take_out(self.home, self.anna)
        self.confirm()
        self.wait(days=1)
        quibs.bring_in(self.away, self.anna, quib.asset)
        quib.refresh_from_db()
        # Two hours of its day were used up there.
        self.assertAlmostEqual(quib.paid_until - self.moment.timestamp(), DAY - 7200, delta=10)
        self.assertEqual((Upkeep.objects.count(), quib.garden), (paid, self.away))

    def test_growing_up_in_another_game_earns_no_bonus(self):
        quib = self.out()
        quibs.bring_in(self.away, self.anna, quib.asset)
        self.wait(hours=2)
        state = game.visit(self.away, self.anna)[1]
        self.assertEqual((state['pet']['stage'], state['grown_bonus']), (2, '0'))
        keeper = self.keeper(self.anna, self.away)
        self.assertFalse(keeper.proof_entries.filter(kind='grown').exists())
        ok, findings = proof.check_proof(proof.build_proof(keeper, game.earned(keeper), 'anna'))
        self.assertTrue(ok, findings)

    def test_someone_who_got_it_can_play_with_it(self):
        quib = self.out()
        self.ledger['anna', quib.asset], self.ledger['ben', quib.asset] = 0, to_sats(1)
        self.refuses('not in your wallet', quibs.bring_in, self.away, self.anna, quib.asset)
        quibs.bring_in(self.away, self.ben, quib.asset)
        quib.refresh_from_db()
        self.assertEqual(quib.keeper.user, self.ben)

    def test_it_has_no_new_day_with_the_next_player(self):
        quib, today = self.out(), self.moment.date()
        Keeper.objects.filter(pk=quib.keeper_id).update(
            play_day=today, play_today=150, earned_day=int(self.moment.timestamp() // DAY), earned_today=90 * 10 ** 8)
        self.ledger['anna', quib.asset], self.ledger['ben', quib.asset] = 0, to_sats(1)
        quibs.bring_in(self.away, self.ben, quib.asset)
        keeper = self.keeper(self.ben, self.away)
        self.assertEqual((keeper.play_day, keeper.play_today), (today, 150))
        self.assertGreaterEqual(keeper.earned_today, 90 * 10 ** 8)
        self.wait(days=1)
        self.assertEqual(game._Turn(self.keeper(self.ben, self.away)).catches_left(), self.away.rules['catches_per_day'])

    def test_an_egg_pays_nothing_before_it_hatches(self):
        quib = self.adopt()
        quibs.take_out(self.home, self.anna)
        self.confirm()
        quibs.bring_in(self.away, self.anna, quib.asset)
        quib.refresh_from_db()
        self.assertEqual((quib.garden, quib.paid_until, Upkeep.objects.count()), (self.away, None, 0))
        game.act(self.away, self.anna, 'hatch', {'utc_offset': 0})
        quib.refresh_from_db()
        self.assertAlmostEqual(quib.paid_until - self.moment.timestamp(), 3 * DAY, delta=5)
        self.assertNotIn('guest', self.keeper(self.anna, self.away).pet)

    def test_a_move_that_never_happened_is_taken_back(self):
        quib = self.out()
        log, until = quib.upkeep_log, quib.paid_until
        quibs.bring_in(self.away, self.anna, quib.asset)
        self.fail('quibloom_bring_in')
        quib.refresh_from_db()
        self.assertEqual((quib.status, quib.garden, quib.home), ('out', self.home, self.home))
        self.assertEqual((quib.upkeep_log, quib.paid_until, quib.upkeep_kept), (log, until, {}))
        self.assertIsNone(Upkeep.objects.get().settled_at)
        self.assertTrue(proof.check_stats(quib.saved, quib)[0])

    def test_one_that_leaves_elsewhere_can_be_burned(self):
        quib = self.out()
        quibs.bring_in(self.away, self.anna, quib.asset)
        self.confirm()
        self.ledger[self.away.pot.address, self.away.coin] = to_sats(10 ** 6)
        for _day in range(8):
            self.wait(hours=12)
            pet = self.keeper(self.anna, self.away).pet
            keeper = self.keeper(self.anna, self.away)
            keeper.pet = {**pet, **dict.fromkeys(('food', 'joy', 'clean', 'rest'), 100.0)}
            keeper.care_from, keeper.care_log = keeper.pet, []
            keeper.save()
            game.visit(self.away, self.anna)
        quibs.leave_unpaid_quibs(self.away)
        quib.refresh_from_db()
        self.assertEqual((quib.status, quib.left_reason), ('left', 'unpaid'))
        ok, findings = proof.check_leaving(proof.leaving_proof(quib))
        self.assertTrue(ok, findings)

    def test_a_quib_of_the_other_network_is_not_there(self):
        quib = self.out()
        Garden.objects.filter(pk=self.home.pk).update(network_mode='mainnet')
        self.assertEqual(quibs.movable(self.away, self.anna), [])
        self.refuses('not a quib that can come', quibs.bring_in, self.away, self.anna, quib.asset)


class SwapTests(MovingTestCase):
    def setUp(self):
        super().setUp()
        self.first = self.out()
        self.second = self.hatched()
        self.confirm()

    def test_both_move_in_one_transaction(self):
        before, sent = self.held('anna', EVR), len(self.signed)
        quibs.swap(self.home, self.anna, self.first.asset)
        self.assertEqual(len(self.signed), sent + 1)
        self.assertEqual((self.status(self.first), self.status(self.second)), ('playing', 'out'))
        self.assertEqual((self.held('anna', self.second.asset), self.held('anna', self.first.asset)), (1, 0))
        self.assertEqual(self.held(self.first.vault.address, self.first.asset), 1)
        self.assertEqual(self.held(self.second.vault.address, EVR), 0)
        # What was set aside for one comes back, and the same goes in for the other.
        self.assertEqual(before - self.held('anna', EVR), FEE)
        self.assertEqual(QuibMove.objects.filter(action__kind='quibloom_swap').count(), 2)
        self.assertTrue(proof.check_stats(self.second.saved, self.second)[0])
        self.confirm()
        quibs.swap(self.home, self.anna, self.second.asset)
        self.assertEqual((self.status(self.first), self.status(self.second)), ('out', 'playing'))

    def test_for_one_from_another_game(self):
        self.confirm()
        self.garden = self.away
        third = self.hatched()
        quibs.swap(self.away, self.anna, self.first.asset)
        self.first.refresh_from_db()
        self.assertEqual((self.first.garden, self.status(third)), (self.away, 'out'))
        self.assertAlmostEqual(self.first.paid_until - self.moment.timestamp(), DAY, delta=5)

    def test_a_swap_that_never_happened_is_taken_back(self):
        pet = self.keeper(self.anna, self.home).pet['form']
        quibs.swap(self.home, self.anna, self.first.asset)
        self.fail('quibloom_swap')
        self.assertEqual((self.status(self.first), self.status(self.second)), ('out', 'playing'))
        self.assertEqual(self.keeper(self.anna, self.home).pet['form'], pet)
        self.assertEqual((self.second.saved, self.second.keeper), ({}, self.keeper(self.anna, self.home)))

    def test_not_when_the_one_that_plays_is_about_to_leave(self):
        keeper = self.keeper(self.anna, self.home)
        keeper.pet.update(food=0.0, clean=0.0)
        keeper.care_from, keeper.care_log = keeper.pet, []
        keeper.save()
        self.refuses('about to leave', quibs.swap, self.home, self.anna, self.first.asset)
        self.assertEqual((self.status(self.first), self.status(self.second)), ('out', 'playing'))

    def test_only_with_one_in_the_wallet(self):
        self.refuses('not a quib', quibs.swap, self.home, self.anna, self.second.asset)
        self.ledger['anna', self.first.asset] = 0
        self.refuses('not in your wallet', quibs.swap, self.home, self.anna, self.first.asset)
        self.assertEqual(self.status(self.second), 'playing')
