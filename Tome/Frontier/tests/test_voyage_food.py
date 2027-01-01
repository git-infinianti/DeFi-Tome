"""Food and expeditions: a quib on a ship is fed there, and stays aboard until its ship is home. Towns from before keep their rules."""
from unittest.mock import patch

from Frontier import options
from Frontier.clock import DAY, HOUR
from Frontier.draws import NONE, Draws
from Frontier.models import Pantry, Voyage
from Frontier.testing import SATS
from Frontier.tests.test_voyages import VoyageCase, secret_for


class FoodAtSeaCase(VoyageCase):
    waits = True  # whether the town has voyage_food_waits

    def left(self, settler, quib):
        """Seconds until a quib is hungry, as its player sees it."""
        return self.see(settler)['upkeep']['quibs'][quib.pk]['left']

    def fed_until(self, quib):
        return Pantry.objects.get(resident=quib).fed_until

    def come_home(self, ship, wanted, late=0):
        """Let a ship that sailed come home with this result, late seconds after it is due.

        Unlike end(), the result comes from the block that the ship waits for, so that the record can be done again.
        """
        ship.refresh_from_db()
        secret = secret_for(ship, wanted)

        def look(land):
            found = self.draws(land)
            return Draws(found.tip, {**found.blocks, ship.draw_height: secret})
        with patch('Frontier.draws.look', look):
            self.wait(ship.due + late - self.time)
        ship.refresh_from_db()
        return ship


class FoodAtSeaTests(FoodAtSeaCase):
    def test_a_ship_that_fails(self):
        ann = self.sailor(1000, (30_000,), berry=100_000)
        bob, cat = self.sailor(1000, (30_000,)), self.sailor(1000, (30_000,))
        quib = ann.quibs[0]
        self.do(ann, 'feed', residents=[quib.pk], days=7)
        fed = self.fed_until(quib)
        self.assertEqual(fed, self.time + 7 * DAY)
        ship = self.ship(ann, 'reef')
        self.join(ann, ship, 400, quib)
        self.wait(HOUR)  # at the pier
        self.join(bob, ship, 400, bob.quibs[0])
        self.join(cat, ship, 200, cat.quibs[0])
        ship.refresh_from_db()
        self.assertEqual((ship.status, ship.due - ship.sailed_at), (Voyage.SAILING, 72 * HOUR))
        pier, sea, rest = HOUR, 72 * HOUR, 2 * HOUR
        self.assertEqual(self.left(ann, quib), 7 * DAY - (0 if self.waits else pier))
        ship = self.come_home(ship, None, HOUR)
        quib.refresh_from_db()
        self.assertEqual((ship.status, quib.job, quib.job_data.get('tired'), quib.job_ends), (Voyage.LOST, 'voyage', True, ship.due + rest))
        # An hour into its rest it has eaten nothing since it went to the pier.
        self.assertEqual(self.left(ann, quib), 7 * DAY - (0 if self.waits else pier + sea))
        self.wait(HOUR)
        quib.refresh_from_db()
        self.assertEqual(quib.job, '')
        self.assertEqual(self.fed_until(quib), fed + rest + (pier + sea if self.waits else 0))

    def test_fed_at_the_pier(self):
        ann = self.sailor(100, berry=100_000)
        quib = ann.quibs[0]
        ship = self.ship(ann)
        self.join(ann, ship, None, quib)
        self.wait(3 * HOUR)
        self.do(ann, 'feed', residents=[quib.pk], days=7)
        fed = self.time + 7 * DAY
        self.assertEqual(self.left(ann, quib), 7 * DAY)
        self.join(ann, ship, 50)
        ship.refresh_from_db()
        self.assertEqual(ship.status, Voyage.SAILING)
        lost = 0 if self.waits else 3 * HOUR  # the time at the pier
        self.assertEqual(self.left(ann, quib), 7 * DAY - lost)
        ship = self.come_home(ship, 0)
        quib.refresh_from_db()
        self.assertEqual((ship.status, quib.job), (Voyage.BACK, ''))
        self.assertEqual(self.fed_until(quib), fed + 6 * HOUR - lost)
        self.assertEqual(self.left(ann, quib), 7 * DAY - lost)

    def test_a_crew_stays_aboard_until_the_block_is_known(self):
        ann = self.sailor(100)
        quib = ann.quibs[0]
        fed = self.time + 24 * HOUR  # the first day is on the house
        ship = self.ship(ann, coins='50', residents=[quib.pk])
        self.assertEqual(ship.status, Voyage.SAILING)
        with patch('Frontier.draws.look', lambda land: NONE):
            self.wait(6 * HOUR + 600)
        ship.refresh_from_db()
        quib.refresh_from_db()
        self.assertEqual((ship.status, ship.secret), (Voyage.SAILING, ''))
        self.assertEqual(quib.job, 'voyage' if self.waits else '')
        ship = self.come_home(ship, None, HOUR)
        quib.refresh_from_db()
        self.assertEqual(ship.status, Voyage.LOST)
        if self.waits:
            self.assertEqual((quib.job, quib.job_data.get('tired'), quib.job_ends), ('voyage', True, ship.due + 2 * HOUR))
            self.wait(HOUR)
            quib.refresh_from_db()
        self.assertEqual(quib.job, '')
        self.assertEqual(self.fed_until(quib), fed + 6 * HOUR + (2 * HOUR if self.waits else 0))

    def test_called_off_without_the_network(self):
        ann = self.sailor(100)
        quib = ann.quibs[0]
        ship = self.ship(ann, coins=10, residents=[quib.pk])
        with patch('Frontier.draws.look', lambda land: NONE):
            self.wait(25 * HOUR)
        ship.refresh_from_db()
        quib.refresh_from_db()
        if self.waits:
            # Calling a ship off needs no block.
            self.assertEqual((ship.status, ship.due, self.has(ann), quib.job), (Voyage.OFF, ship.opened_at + 24 * HOUR, 100 * SATS, ''))
        else:
            self.assertEqual((ship.status, quib.job), (Voyage.GATHERING, 'voyage'))
        self.wait(1)
        ship.refresh_from_db()
        self.assertEqual((ship.status, ship.due, self.has(ann)), (Voyage.OFF, ship.opened_at + 24 * HOUR, 100 * SATS))

    def test_one_that_joined_late(self):
        """While the network was away, a ship that sails when it is back waited at the pier. Its time at sea begins when it sailed."""
        ann, bob = self.sailor(100), self.sailor(100)
        opened = self.time
        ship = self.ship(ann, coins=25, residents=[ann.quibs[0].pk])
        with patch('Frontier.draws.look', lambda land: NONE):
            self.wait(25 * HOUR)
            self.join(bob, ship, None, bob.quibs[0])
        joined = self.time
        self.wait(1)
        ship.refresh_from_db()
        self.assertEqual((ship.status, ship.sailed_at), (Voyage.SAILING, opened + 24 * HOUR))
        ship = self.come_home(ship, 0)
        self.assertEqual(ship.status, Voyage.BACK)
        mine, late = ann.quibs[0], bob.quibs[0]
        if self.waits:
            self.assertEqual(self.fed_until(mine), opened + DAY + 24 * HOUR + 6 * HOUR)
            self.assertEqual(self.fed_until(late), joined + DAY + 5 * HOUR)
        else:
            self.assertEqual(self.fed_until(mine), opened + DAY + 6 * HOUR)
            self.assertEqual(self.fed_until(late), joined + DAY + 6 * HOUR)


class OldTownTests(FoodAtSeaTests):
    """A town from before the option: everything as it was."""
    CHOSEN = {'voyage_food_waits': False}
    waits = False

    def test_towns_from_before(self):
        self.assertFalse(options.from_json({})['voyage_food_waits'])
        self.assertTrue(options.defaults()['voyage_food_waits'])
        self.assertTrue(options.read({})['voyage_food_waits'])
        self.assertFalse(self.land.rules['voyage_food_waits'])
