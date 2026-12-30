import copy
import json
from decimal import Decimal

from django.db import transaction
from django.test import TestCase

from Practice.models import ChainAction

from . import game, proof, test_proof, upkeep
from .care import DAY, GONE, HOUR
from .models import Quib, Upkeep
from .test_game import UPKEEP_IN_COIN, PlayerMixin, open_garden


class UpkeepMixin(PlayerMixin):
    options = UPKEEP_IN_COIN

    def now(self):
        return self.moment.timestamp()

    def earn(self, amount):
        """As if it had been carried over from an earlier proof."""
        self.change_keeper(earned_sats=proof.sats(Decimal(amount)))

    def cared_for(self, days):
        """Days go by and the pet is always well, in a new stretch of care each day."""
        for _day in range(days):
            self.wait(days=1)
            self.change_pet(food=100, rest=100, joy=100, clean=100, neglect_seconds=0, last_time=self.now())

    def pay(self, period='day', count=1):
        return upkeep.pay_from_earned(self.garden, self.user, period, count)

    def cannot_pay(self, *what):
        with self.assertRaises(game.GameError) as caught:
            self.pay(*what)
        return str(caught.exception)

    def let_leave(self):
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            return upkeep.leave_unpaid(keeper, self.quib())

    def left_days(self):
        """How many days are paid, seen from now."""
        return round((self.state()['upkeep']['paid_until'] - self.now()) / DAY, 6)


class PayingTests(UpkeepMixin, TestCase):
    def test_the_first_days_begin_with_hatching(self):
        self.state()
        game_state = self.hatch()[1]
        self.assertEqual(game_state['upkeep'], {
            'paid_until': self.now() + 3 * DAY, 'overdue': False, 'leaves_at': self.now() + 6 * DAY, 'days_owed': 0,
        })
        self.assertEqual(self.quib().upkeep_log, [[self.now(), 'hatched', 3 * DAY]])

    def test_an_egg_has_nothing_to_pay(self):
        self.hatch()
        self.let_go()
        self.assertIsNone(self.state()['upkeep'])
        self.assertEqual(self.quib().left_reason, 'neglect')
        self.assertIn('no quib', self.cannot_pay())

    def test_paying_from_what_was_earned(self):
        self.hatch()
        self.earn(100)
        paid = self.pay('week')
        self.assertEqual((paid.amount, paid.period, paid.count, paid.action), (60, 'week', 1, None))
        self.assertEqual(paid.settled_at, self.moment)
        self.assertEqual((paid.entry.kind, paid.entry.amount_sats), ('upkeep', 60 * 10 ** 8))
        self.assertEqual(self.state()['earned'], '40')
        quib = self.quib()
        self.assertEqual(quib.upkeep_log[1], [self.now(), 'paid', 7 * DAY, 'week', 1, '60', ''])
        self.assertEqual(quib.paid_until, upkeep.paid_until(quib.upkeep_log))
        self.assertEqual(self.left_days(), 10)

    def test_what_cannot_be_paid(self):
        self.hatch()
        self.earn(15)
        self.assertIn('15', self.cannot_pay('day', 2))
        for what in (('hour', 1), (None, 1), ([], 1), ('day', 0), ('day', 13), ('day', True), ('day', '2')):
            self.cannot_pay(*what)
        self.earn(100000)
        self.assertIn('2 years', self.cannot_pay('year', 2))
        self.pay('year')
        game.pause(self.garden)
        self.assertIn('paused', self.cannot_pay())
        self.assertEqual(Upkeep.objects.count(), 1)

    def test_what_was_earned_is_no_evr(self):
        self.garden = open_garden()
        self.hatch()
        self.earn(100)
        self.assertIn('test EVR, from your wallet', self.cannot_pay())
        self.garden = open_garden(coin='EVR', units=8)
        self.hatch()
        self.earn(1)
        self.assertEqual((self.pay().amount, self.state()['earned']), (Decimal('0.1'), '0.9'))
        self.assertIsNone(self.garden.upkeep_vault)

    def test_only_what_is_offered(self):
        self.garden = game_without(self.garden, 'upkeep_day')
        self.assertEqual([offer['period'] for offer in upkeep.offered(self.garden.rules)], ['week', 'month', 'year'])
        self.hatch()
        self.earn(100)
        self.cannot_pay('day')

    def test_paying_late_goes_on_from_the_day_it_was_due(self):
        self.hatch()
        self.cared_for(4)
        state = self.state()
        self.assertEqual((state['upkeep']['overdue'], state['upkeep']['days_owed']), (True, 2))
        self.assertEqual((state['can_take_out'], 'not paid' in state['why_not']), (False, True))
        self.earn(20)
        self.pay('day', 1)
        self.assertEqual(self.state()['upkeep']['days_owed'], 1)
        self.pay('day', 1)
        state = self.state()
        self.assertEqual((state['upkeep']['overdue'], self.left_days(), state['can_take_out']), (False, 1, True))


def game_without(garden, *keys):
    garden.options = {**garden.options, **dict.fromkeys(keys, '0')}
    garden.save()
    return garden


class NoUpkeepTests(UpkeepMixin, TestCase):
    def test_a_game_from_before_goes_on_without(self):
        self.garden.options = {k: v for k, v in self.garden.options.items() if not k.startswith('upkeep_')}
        self.garden.save()
        self.hatch()
        self.cared_for(9)
        state = self.state()
        self.assertEqual((state['upkeep'], state['can_take_out']), (None, True))
        self.assertNotIn('upkeep', state['burn_rule'])
        self.assertFalse(self.let_leave())
        self.assertIn('no quib', self.cannot_pay())


class StandingStillTests(UpkeepMixin, TestCase):
    def test_a_pause_while_it_is_not_paid(self):
        self.hatch()
        self.cared_for(5)
        before = self.state()['upkeep']
        game.pause(self.garden)
        self.wait(days=30)
        during = self.state()['upkeep']
        self.assertEqual(during['leaves_at'] - self.now(), before['leaves_at'] - self.now() + 30 * DAY)
        self.assertFalse(self.let_leave())
        game.reopen(self.garden)
        self.assertEqual(self.state()['upkeep'], during)
        self.assertEqual(self.quib().upkeep_log[-1][2:], [30 * DAY, 'pause'])

    def test_an_outage_across_the_day_it_is_due(self):
        self.hatch()
        self.cared_for(2)
        self.wait(hours=1)
        start = self.now()
        self.wait(days=3)
        with transaction.atomic():
            game.stand_still(self.garden, start, self.now())
        self.assertAlmostEqual(self.left_days(), 1 - 1 / 24, 5)
        self.assertEqual(self.quib().upkeep_log[-1][1:], ['still', 3 * DAY, 'outage'])

    def test_a_year_in_a_wallet(self):
        self.hatch()
        self.wait(hours=1)
        quib = self.take_out()
        self.wait(days=365)
        self.bring_in(quib)
        self.assertAlmostEqual(self.left_days(), 3 - 1 / 24, 5)
        self.assertEqual(self.quib().upkeep_log[-1][2:], [365 * DAY, 'out'])
        self.wait(hours=1)
        self.assertAlmostEqual(self.left_days(), 3 - 2 / 24, 5)

    def test_a_skipped_day_does_not_cost_upkeep(self):
        self.hatch()
        self.give(skip_day=1)
        self.act('use', item='skip_day')
        self.assertEqual(self.left_days(), 3)


class LeavingTests(UpkeepMixin, TestCase):
    def document(self):
        return json.loads(json.dumps(proof.leaving_proof(self.quib())))

    def test_unpaid_for_too_long(self):
        self.hatch()
        self.earn(10)
        self.pay()
        self.cared_for(6)
        self.assertFalse(self.let_leave())
        self.cared_for(1)
        self.assertTrue(self.let_leave())
        self.assertFalse(self.let_leave())
        quib, state = self.quib(), self.state()
        self.assertEqual((quib.status, quib.left_reason, quib.left_at), (Quib.STATUS_LEFT, 'unpaid', self.moment))
        self.assertEqual((state['pet']['stage'], state['quib']['left_reason'], state['upkeep']), (GONE, 'unpaid', None))
        ok, findings = proof.check_leaving(self.document())
        self.assertTrue(ok, findings)
        self.assertIn('1 payment', findings[1][1])

    def test_forged_leaving(self):
        self.hatch()
        self.earn(10)
        self.pay()
        self.cared_for(7)
        self.let_leave()
        real = self.document()

        def change(edit):
            forged = copy.deepcopy(real)
            edit(forged)
            self.assertFalse(proof.check_leaving(forged)[0], forged)
        change(lambda d: d.update(left_at=d['left_at'] - HOUR))
        change(lambda d: d['upkeep_log'][0].__setitem__(2, DAY))
        change(lambda d: d['upkeep_log'][1].__setitem__(2, 0))
        change(lambda d: d['upkeep_log'][1].__setitem__(5, '9'))
        change(lambda d: d['upkeep_log'][1].__setitem__(3, 'hour'))
        change(lambda d: d['upkeep_log'].append([d['left_at'], 'still', -DAY, 'pause']))
        change(lambda d: d['upkeep_log'].append([d['left_at'], 'held', DAY]))
        change(lambda d: d.update(upkeep_log=[]))
        change(lambda d: d['rules'].update(upkeep_grace_days=1))
        change(lambda d: d.pop('reason'))

    def test_more_time_when_the_fund_owes_the_player(self):
        self.hatch()
        self.cared_for(8)
        with transaction.atomic():
            upkeep.hold(game.current_quib(game.locked_keeper(self.garden, self.user)), self.now())
        self.assertFalse(self.let_leave())
        self.assertEqual(self.state()['upkeep']['leaves_at'], self.now() + DAY)
        self.cared_for(1)
        self.assertTrue(self.let_leave())
        ok, findings = proof.check_leaving(self.document())
        self.assertTrue(ok, findings)
        self.assertIn('more time', findings[1][1])

    def test_not_while_a_payment_is_on_its_way(self):
        self.hatch()
        self.cared_for(7)
        action = ChainAction.objects.create(user=self.user, kind='x', summary='x', txid='up', status='sent')
        Upkeep.objects.create(quib=self.quib(), keeper=self.keeper(), period='day', count=1, amount=10, action=action)
        self.assertFalse(self.let_leave())
        ChainAction.objects.filter(pk=action.pk).update(status='failed')
        self.assertTrue(self.let_leave())

    def test_a_payment_that_never_happened_is_taken_out_again(self):
        self.hatch()
        quib, line = self.quib(), [self.now(), 'paid', DAY, 'day', 1, '10', 'abc']
        until = quib.paid_until
        upkeep.add_time(quib, line)
        self.assertEqual(quib.paid_until, until + DAY)
        self.assertTrue(upkeep.remove_time(self.quib(), line))
        self.assertFalse(upkeep.remove_time(self.quib(), line))
        self.assertEqual(self.quib().paid_until, until)

    def test_after_a_quib_left_the_next_one_can_come(self):
        self.hatch()
        self.cared_for(7)
        self.let_leave()
        self.hatch()
        self.assertEqual(self.left_days(), 3)


class TakingOutTests(UpkeepMixin, TestCase):
    def test_not_while_it_is_about_to_leave(self):
        self.hatch()
        self.change_pet(food=0, rest=0)
        self.wait(minutes=5)
        state = self.state()
        self.assertFalse(state['can_take_out'])
        self.assertIn('needs are empty', state['why_not'])
        with self.assertRaisesMessage(game.GameError, state['why_not']):
            self.take_out()
        self.assertEqual(game.leave_timer(self.keeper(), self.quib()), 'neglect')
        with transaction.atomic():
            game.stop_quib(game.locked_keeper(self.garden, self.user), even_leaving=True)

    def test_an_egg_can_always_go(self):
        self.hatch()
        self.assertTrue(self.state()['can_take_out'])

    def test_the_stats_are_kept_exactly(self):
        self.hatch()
        self.wait(hours=2)
        self.act('feed', kind='sun')
        self.wait(hours=3)
        self.state()
        keeper, at = self.keeper(), self.now()
        record = json.loads(json.dumps(proof.stats_record(self.quib(), keeper.pet, at)))
        self.assertEqual((record['stage'], record['age_hours'], record['sun_fed'], record['taken_out']), ('Baby', 5, 1, at))
        self.assertNotIn('collection', record['pet'])
        # Writing it down takes a while, in which the player looks again.
        self.wait(seconds=40)
        self.state()
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            quib = game.current_quib(keeper)
            quib.pet, quib.status = game.stop_quib(keeper, at=at), Quib.STATUS_OUT
            quib.save()
        self.assertEqual(proof.check_stats(record, self.quib()), (True, [
            ('Stats', 'The site has kept exactly these stats, and the quib goes on from them.', True),
        ]))
        for change in ({'form': 'x'}, {'extra': 1}, {'taken_out': 5}, {'pet': None}):
            self.assertFalse(proof.check_stats({**record, **change}, self.quib())[0], change)
        self.assertFalse(proof.check_stats(None, self.quib())[0])
        self.wait(days=1)
        self.bring_in(self.quib())
        self.assertAlmostEqual(self.state()['pet']['age_seconds'], 5 * HOUR)

    def test_the_stats_must_still_be_right(self):
        self.hatch()
        at = self.now()
        self.wait(hours=1)
        self.act('light', on=False)
        with self.assertRaises(game.GameError), transaction.atomic():
            game.stop_quib(game.locked_keeper(self.garden, self.user), at=at)


class UpkeepProofTests(PlayerMixin, TestCase):
    options = {**test_proof.ProofTests.options, **UPKEEP_IN_COIN}
    collect = test_proof.ProofTests.collect
    play_a_day = test_proof.ProofTests.play_a_day
    assertRight = test_proof.ProofTests.assertRight

    def test_upkeep_is_subtracted(self):
        self.play_a_day()
        earned = game.earned(self.keeper())
        upkeep.pay_from_earned(self.garden, self.user, 'day', 1)
        built = self.collect()
        self.assertIn('upkeep', [entry['kind'] for entry in built['entries']])
        self.assertEqual(Decimal(built['amount']), earned - 10)
        findings = self.assertRight(built)
        self.assertIn('Upkeep', [label for label, _detail, _ok in findings])
        for edit in ({'count': 2}, {'period': 'week'}, {'seconds': 5}, {'time': None}):
            forged = copy.deepcopy(built)
            next(e for e in forged['entries'] if e['kind'] == 'upkeep')['data'].update(edit)
            self.assertFalse(proof.check_proof(forged)[0], edit)
        forged = copy.deepcopy(built)
        next(e for e in forged['entries'] if e['kind'] == 'upkeep')['amount'] = '9'
        self.assertFalse(proof.check_proof(forged)[0])
        forged = copy.deepcopy(built)
        forged['entries'] = [entry for entry in forged['entries'] if entry['kind'] != 'upkeep']
        self.assertFalse(proof.check_proof(forged)[0])

    def test_upkeep_paid_from_what_was_carried_over(self):
        self.play_a_day()
        self.collect(part=Decimal('0.5'))
        upkeep.pay_from_earned(self.garden, self.user, 'day', 1)
        self.assertLess(proof.open_sats(self.keeper()), 0)
        self.assertRight(self.collect())
