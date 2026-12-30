from datetime import timedelta
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase, TransactionTestCase

from Settings.networks import set_site_network

from . import game, proof, uptime
from .care import GONE
from .models import Garden, Heartbeat, Outage, Quib
from .test_game import PlayerMixin


class UptimeMixin(PlayerMixin):
    def setUp(self):
        super().setUp()
        uptime.beat(self.moment, serving=True)

    def beat(self, serving=True):
        return uptime.beat(self.moment, serving=serving)

    def run_for(self, minutes):
        """The site runs, and nobody visits."""
        for _ in range(minutes):
            self.wait(minutes=1)
            self.assertIsNone(self.beat())


class OutageTests(UptimeMixin, TestCase):
    def test_the_first_beat_makes_no_outage(self):
        self.assertEqual((Heartbeat.objects.get().beat_at, Outage.objects.count()), (self.moment, 0))

    def test_a_running_site_lets_time_pass(self):
        self.hatch()
        self.run_for(minutes=60)
        self.assertEqual(Outage.objects.count(), 0)
        self.assertAlmostEqual(self.state()['pet']['food'], 86)

    def test_no_pet_leaves_while_the_site_is_off(self):
        self.hatch()
        self.run_for(minutes=60)
        last = self.moment
        self.wait(days=9)
        outage = self.beat()
        self.assertEqual((outage.start, outage.end), (last, self.moment))
        state = self.state()
        self.assertAlmostEqual(state['pet']['food'], 86)
        self.assertEqual((state['quib']['status'], state['pet']['last_time']), ('playing', self.moment.timestamp()))
        self.assertIsNone(self.beat())
        self.run_for(minutes=60)
        self.assertAlmostEqual(self.state()['pet']['food'], 72)

    def test_no_pet_is_neglected_while_the_game_is_closed(self):
        self.hatch()
        set_site_network('mainnet')
        self.run_for(minutes=60 * 24)
        with patch.object(uptime, 'is_serving', return_value=True):
            self.assertEqual(uptime.now('testnet'), Heartbeat.objects.get(network_mode='testnet').beat_at)
        set_site_network('testnet')
        self.assertIsNotNone(self.beat())
        self.assertAlmostEqual(self.state()['pet']['food'], 100)

    def test_the_care_is_proved_with_a_gap(self):
        self.hatch()
        self.run_for(minutes=30)
        self.wait(hours=20)
        self.beat()
        self.run_for(minutes=30)
        self.state()
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            proof.seal_care(keeper)
            built = proof.build_proof(keeper, game.earned(keeper), 'address')
        ok, findings = proof.check_proof({**built, 'amount': '1', 'carried_out': proof.plain(proof.coins(keeper.earned_sats) - 1)})
        self.assertTrue(ok, findings)
        self.assertEqual(len(built['entries']), 2)

    def test_a_pet_that_was_gone_before_the_outage_is_gone(self):
        self.hatch()
        # The site ran, but nobody looked at this pet until after the outage.
        self.wait(hours=60)
        Heartbeat.objects.update(beat_at=self.moment)
        self.wait(days=1)
        self.beat()
        self.assertEqual(self.quib().status, Quib.STATUS_LEFT)
        self.assertEqual(self.state()['pet']['stage'], GONE)

    def test_a_player_who_was_seen_in_between(self):
        self.hatch()
        self.run_for(minutes=30)
        self.state()
        # Seen two minutes after the last beat, just before the site went off.
        Heartbeat.objects.update(beat_at=self.moment - timedelta(minutes=2))
        self.wait(minutes=30)
        self.assertIsNotNone(self.beat())
        self.assertAlmostEqual(self.state()['pet']['food'], 93)

    def test_making_up_for_it_twice_changes_nothing(self):
        self.hatch()
        self.run_for(minutes=60)
        start = self.moment
        self.wait(days=2)
        for _ in range(2):
            game.stand_still(self.garden, start.timestamp(), self.moment.timestamp())
        self.assertAlmostEqual(self.state()['pet']['food'], 86)

    def test_a_paused_game_waits_for_its_own_end(self):
        self.hatch()
        game.pause(self.garden)
        self.wait(days=3)
        self.beat()
        self.assertEqual(self.garden.status, Garden.STATUS_PAUSED)
        self.wait(minutes=1)
        game.reopen(self.garden)
        self.assertAlmostEqual(self.state()['pet']['food'], 100)

    def test_a_clock_that_goes_back(self):
        self.moment -= timedelta(hours=3)
        self.assertIsNone(self.beat())
        self.assertEqual(Heartbeat.objects.get().beat_at, self.moment)


class CommandTests(UptimeMixin, TestCase):
    """A command that is started now and then, while the site itself may be off."""

    def test_it_lets_no_time_pass_that_players_did_not_have(self):
        self.hatch()
        for _ in range(400):
            self.wait(minutes=4)
            self.beat(serving=False)
            state = self.state()
        self.assertEqual(state['pet']['food'], 100)
        self.assertGreater(Outage.objects.count(), 0)

    def test_it_never_begins_the_count(self):
        Heartbeat.objects.all().delete()
        self.assertIsNone(self.beat(serving=False))
        self.assertFalse(Heartbeat.objects.exists())


class ServingMixin(PlayerMixin):
    """This process is a web server that just started."""

    def setUp(self):
        super().setUp()
        for name, value in (('_thread_of', None), ('_beaten_at', {}), ('is_serving', lambda: True)):
            change = patch.object(uptime, name, value)
            change.start()
            self.addCleanup(change.stop)
        thread = patch.object(uptime.threading, 'Thread')
        self.thread = thread.start()
        self.addCleanup(thread.stop)
        real = patch.object(uptime.time, 'time', lambda: self.moment.timestamp())
        real.start()
        self.addCleanup(real.stop)


class EnsureTests(ServingMixin, TransactionTestCase):
    """In a web server, every visit notices an outage by itself."""

    def test_a_visit_after_the_computer_slept(self):
        self.hatch()
        self.wait(days=5)
        self.assertAlmostEqual(self.state()['pet']['food'], 100)
        self.assertEqual((Outage.objects.count(), self.thread.call_count), (1, 1))

    def test_it_writes_only_now_and_then(self):
        self.state()
        with patch.object(uptime, 'beat') as beat:
            self.wait(seconds=5)
            self.state()
            self.assertFalse(beat.called)
            self.wait(seconds=30)
            self.state()
            self.assertTrue(beat.called)

    def test_an_outage_that_was_undone_is_noticed_again(self):
        self.hatch()
        self.wait(days=5)
        try:
            with transaction.atomic():
                uptime.ensure()
                raise ZeroDivisionError
        except ZeroDivisionError:
            pass
        self.assertEqual(Outage.objects.count(), 0)
        self.assertAlmostEqual(self.state()['pet']['food'], 100)

    def test_the_thread_survives_trouble(self):
        naps = iter([None, None])
        with patch.object(uptime, 'beat', side_effect=[ValueError, None, None]) as beat, \
                patch.object(uptime.time, 'sleep', side_effect=lambda seconds: next(naps)), \
                patch.object(uptime, 'connection'), patch.object(uptime, 'close_old_connections'), \
                self.assertLogs(uptime.logger, 'ERROR'), self.assertRaises(StopIteration):
            uptime._beat_on()
        self.assertEqual(beat.call_count, 3)
