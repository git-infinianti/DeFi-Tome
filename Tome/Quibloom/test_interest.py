"""A quib as a savings deposit. The network is a small ledger, as in test_quibs.py."""
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from Practice.actions import fail_action
from Practice.chain import EVR, NodeUnavailable, to_sats
from Practice.models import ChainAction
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import coin, fund, game, interest, options, quibs, upkeep
from .care import DAY
from .models import Garden, InterestPayout, Keeper, Quib
from .test_coin import FEE, SPARK
from .test_quibs import QuibTestCase

VALUES = options.defaults()


class WorthTests(QuibTestCase):
    def test_a_year_at_each_rate(self):
        deposit = to_sats(100)
        self.assertAlmostEqual(interest.worth(VALUES, 'evr', deposit, 0, 90 * DAY), deposit * .045 * 90 / 365, delta=1)
        self.assertAlmostEqual(interest.worth(VALUES, 'coin', deposit, 400 * DAY, 365 * DAY), deposit * .075, delta=1)
        whole = deposit * (.045 * 90 + .052 * 90 + .06 * 185 + .075 * 35) / 365
        self.assertAlmostEqual(interest.worth(VALUES, 'evr', deposit, 0, 400 * DAY), whole, delta=1)
        # In parts it is the same.
        parts = sum(interest.worth(VALUES, 'evr', deposit, day * DAY, DAY) for day in range(400))
        self.assertAlmostEqual(parts, whole, delta=1)
        self.assertEqual([interest.rate_now(VALUES, 'evr', days * DAY) for days in (0, 90, 364, 999)],
                         [Decimal('4.5'), Decimal('5.2'), 6, Decimal('7.5')])


class InterestTests(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.ledger['anna', EVR] = to_sats(100)
        self.give(self.anna, 5000)
        self.quib = self.hatched()
        # What other players paid before.
        self.add('upkeep1', EVR, to_sats(10))
        interest.look_at_funds(self.garden)

    def care(self, hours=1, garden=None, user=None):
        """The quib is kept perfectly well for some hours."""
        garden, user = garden or self.garden, user or self.anna
        for _hour in range(hours):
            keeper = self.keeper(user, garden)
            pet = {**keeper.pet, 'food': 100, 'rest': 100, 'joy': 100, 'clean': 100, 'neglect_seconds': 0, 'care_left': 4 * 3600.0}
            Keeper.objects.filter(pk=keeper.pk).update(pet=pet, care_from=pet, care_log=[], interest_points=0)
            self.wait(hours=1)
            game.visit(garden, user)

    def earned_interest(self, user=None):
        keeper = self.keeper(user or self.anna)
        return keeper.interest_evr, keeper.interest_coin

    def left(self):
        return Garden.objects.values_list('interest_evr_left', 'interest_coin_left').get(pk=self.garden.pk)

    def test_on_what_was_paid_into_it(self):
        self.assertEqual(interest.deposits(self.quib, self.garden), {'evr': to_sats(5), 'coin': 0})
        self.care()
        evr, in_coin = self.earned_interest()
        full = to_sats(5) * .045 / 365 / 24
        self.assertTrue(full * .9 < evr <= full, (evr, full))
        self.assertEqual(in_coin, 0)
        quibs.pay_upkeep(self.garden, self.anna, 'year', 1)
        self.assertEqual(interest.deposits(self.quib, self.garden), {'evr': to_sats(29), 'coin': to_sats(2400)})
        self.assertEqual(self.earned_interest()[0], evr)  # not on time before it was paid
        self.care()
        more, in_coin = self.earned_interest()
        self.assertAlmostEqual((more - evr) / evr, 29 / 5, delta=.05)
        self.assertAlmostEqual(in_coin / (more - evr), 2400 / 29, delta=.01)

    def test_how_often_someone_looks_makes_no_difference(self):
        ben = self.hatched_for_ben()
        for _minute in range(60):
            self.wait(minutes=1)
            game.visit(self.garden, self.anna)
        game.visit(self.garden, self.ben)
        self.assertGreater(self.earned_interest()[0], 0)
        self.assertAlmostEqual(self.earned_interest()[0], self.earned_interest(self.ben)[0], delta=1)
        self.quib.refresh_from_db()
        ben.refresh_from_db()
        self.assertAlmostEqual(self.quib.cared_for, ben.cared_for, places=3)

    def hatched_for_ben(self):
        self.ledger['ben', EVR] = to_sats(20)
        return self.hatched(self.ben)

    def test_only_while_it_is_cared_for(self):
        self.wait(hours=4)
        game.visit(self.garden, self.anna)
        before = self.earned_interest()
        self.assertGreater(before[0], 0)
        self.wait(hours=8)
        game.visit(self.garden, self.anna)
        self.assertEqual(self.earned_interest(), before)

    def test_not_while_upkeep_is_overdue(self):
        Quib.objects.filter(pk=self.quib.pk).update(upkeep_log=[[self.moment.timestamp(), 'hatched', 0]], paid_until=self.moment.timestamp())
        self.wait(hours=1)
        game.visit(self.garden, self.anna)
        self.assertEqual(self.earned_interest(), (0, 0))

    def test_never_more_than_there_is(self):
        self.ledger['upkeep1', EVR] = 1000
        interest.look(self.garden)
        self.assertEqual(self.left()[0], 1000)
        self.care(3)
        self.assertEqual((self.earned_interest()[0], self.left()[0]), (1000, 0))
        # All of it is promised, so looking again finds nothing more, and what was missed is not made up for.
        interest.look(self.garden)
        self.care()
        self.assertEqual((self.earned_interest()[0], self.left()[0]), (1000, 0))
        self.add('upkeep1', EVR, to_sats(1))
        interest.look(self.garden)
        self.assertEqual(self.left()[0], to_sats(1))
        self.care()
        self.assertLess(self.earned_interest()[0], 1000 + 3000)

    def test_rewards_come_first_in_the_coin(self):
        quibs.pay_upkeep(self.garden, self.anna, 'year', 1)
        need = fund.most_in_a_day(self.garden) * 7
        self.ledger['pot1', SPARK] = fund.owed(self.garden) + need // 2
        interest.look_at_funds(self.garden)
        self.assertLess(self.garden.pace, 10_000)
        self.assertLess(self.left()[1], need // 1000)
        self.ledger['pot1', SPARK] = fund.owed(self.garden) + need + to_sats(3)
        interest.look_at_funds(self.garden)
        self.assertEqual((self.garden.pace, self.left()[1]), (10_000, to_sats(3)))

    def test_collecting_both_at_once(self):
        quibs.pay_upkeep(self.garden, self.anna, 'year', 1)
        self.owe(evr='0.5', in_coin='3.7')
        evr, spark, fund_before, paid = self.held('anna', EVR), self.held('anna'), self.held('pot1'), self.held('upkeep1', EVR)
        self.payers.clear()
        payout = coin.collect_interest(self.garden, self.anna)
        self.assertEqual((payout.evr, payout.coin, self.payers), (Decimal('0.5'), 3, ['anna']))
        self.assertEqual((self.held('anna', EVR) - evr, self.held('anna') - spark), (Decimal('0.5') - FEE, 3))
        self.assertEqual((paid - self.held('upkeep1', EVR), fund_before - self.held('pot1')), (Decimal('0.5'), 3))
        self.assertEqual(self.earned_interest(), (0, to_sats('0.7')))
        self.refuses('more than your interest', coin.collect_interest, self.garden, self.anna)
        # It never happened after all.
        fail_action(payout.action, 'lost')
        self.assertEqual(self.earned_interest(), (to_sats('0.5'), to_sats('3.7')))

    def owe(self, evr, in_coin):
        Keeper.objects.filter(pk=self.keeper(self.anna).pk).update(interest_evr=to_sats(evr), interest_coin=to_sats(in_coin))

    def test_what_cannot_be_collected(self):
        self.refuses('no interest to collect', coin.collect_interest, self.garden, self.ben)
        self.owe(evr='0.005', in_coin=0)
        self.refuses('more than your interest', coin.collect_interest, self.garden, self.anna)
        self.owe(evr=1, in_coin=0)
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', coin.collect_interest, self.garden, self.anna)
        self.assertEqual((self.earned_interest(), InterestPayout.objects.get().action.status), ((to_sats(1), 0), 'failed'))
        # While nobody knows whether it was sent, it is not promised again.
        interest.look(self.garden)
        free = self.left()[0]
        self.answers = [BroadcastUncertain('gone')]
        coin.collect_interest(self.garden, self.anna)
        self.assertEqual(self.earned_interest(), (0, 0))
        interest.look(self.garden)
        self.assertEqual(self.left()[0], free)

    def test_a_new_quib_starts_from_nothing(self):
        quibs.pay_upkeep(self.garden, self.anna, 'month', 1)
        self.confirm()
        self.care(2)
        earned = self.earned_interest()
        new = quibs.reroll(self.garden, self.anna, self.quib.asset, 'again')
        new.refresh_from_db()
        self.assertEqual((interest.deposits(new, self.garden), new.cared_for), ({'evr': to_sats(5), 'coin': 0}, 0))
        # What was earned stays, whatever happens to the quib.
        self.assertGreaterEqual(self.earned_interest()[0], earned[0])

    def test_what_was_paid_stays_in_its_game(self):
        self.care(2)
        away = self.orchard()
        self.confirm()
        quibs.pay_upkeep(self.garden, self.anna, 'month', 1)
        self.confirm()
        quibs.take_out(self.garden, self.anna)
        self.confirm()
        quibs.bring_in(away, self.anna, self.quib.asset)
        self.quib.refresh_from_db()
        # On arrival only EVR is asked, because nobody has the coin of a game before playing it.
        self.assertEqual(interest.deposits(self.quib, away), {'evr': to_sats('5.1'), 'coin': 0})
        self.assertEqual(interest.deposits(self.quib, self.garden)['coin'], to_sats(220))
        self.assertGreater(self.quib.cared_for, 3600)

    def test_a_lost_payment_is_no_deposit(self):
        payment = quibs.pay_upkeep(self.garden, self.anna, 'year', 1)
        fail_action(ChainAction.objects.get(pk=payment.action_id), 'lost')
        self.assertEqual(interest.deposits(self.quib, self.garden), {'evr': to_sats(5), 'coin': 0})

    def test_a_game_with_evr_has_one_of_each(self):
        garden = self.create(title='In EVR', coin_choice='existing', coin=EVR, deposit='5')
        self.assertIsNotNone(garden.upkeep_vault)
        self.assertEqual({garden.rules[key] for key in garden.rules if key.startswith(('upkeep_coin_', 'interest_coin_'))}, {0})
        self.assertGreater(garden.rules['interest_evr_0'], 0)
        self.assertTrue(all(not offer['coin_price'] for offer in upkeep.offered(garden.rules)))

    def test_none_in_a_game_from_before(self):
        self.before_evr()
        self.care()
        self.assertEqual(self.earned_interest(), (0, 0))
        interest.look(self.garden)

    def test_a_game_from_before_it_was_paid_in_both(self):
        """Its rules stay: upkeep is in EVR only. The interest in EVR is new for it."""
        self.garden.options = {key: value for key, value in self.garden.options.items() if not key.startswith(('interest_', 'upkeep_coin_'))}
        self.garden.save()
        self.garden = Garden.objects.get(pk=self.garden.pk)
        self.assertEqual({offer['coin_price'] for offer in upkeep.offered(self.garden.rules)}, {0})
        spark = self.held('anna')
        quibs.pay_upkeep(self.garden, self.anna, 'week', 1)
        self.assertEqual(self.held('anna'), spark)
        self.care()
        self.assertGreater(self.earned_interest()[0], 0)

    def test_the_page(self):
        quibs.pay_upkeep(self.garden, self.anna, 'week', 1)
        self.owe(evr='0.25', in_coin=3)
        self.client.force_login(self.anna)
        with patch('Quibloom.views.refresh_actions'):
            page = self.client.get(reverse('quibloom', args=[self.garden.pk])).content.decode()
            for text in ('5.6 test EVR and 60 Spark', '4.5% in test EVR, 4.5% in Spark', '0.25 test EVR and 3 Spark', 'Collect interest'):
                self.assertIn(text, page)
            answer = self.client.post(reverse('quibloom_interest', args=[self.garden.pk]), follow=True)
            self.assertContains(answer, '0.25 test EVR and 3 Spark of interest is on the way')
            self.assertEqual(InterestPayout.objects.count(), 1)
            for name in ('garden_stats', 'supply_info'):
                with patch(f'Quibloom.coin.{name}', side_effect=NodeUnavailable('off')):
                    page = self.client.get(reverse('quibloom_coin', args=[self.garden.pk])).content.decode()
        for text in ('Quibs earn interest', 'After 365 days of good care', '7.5% a year in test EVR, 7.5% in Spark'):
            self.assertIn(text, page)

