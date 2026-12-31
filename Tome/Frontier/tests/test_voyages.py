import json
import random
from fractions import Fraction
from hashlib import sha256
from unittest.mock import patch

from Casino.limits import confirm_adult, take_break
from Frontier import play, voyages
from Frontier.draws import AHEAD, NONE
from Frontier.models import COIN, CRYSTAL, GOODS, Event, Land, Resident, Voyage, VoyageCrew
from Frontier.options import OptionError, read
from Frontier.testing import BLOCK, SATS, SUPPLY, TownCase, block_hash
from Frontier.turn import TownError, take_turn

HOUR = 3600


def secret_for(voyage, wanted):
    """A secret with which a ship that sails now has this result. wanted: None or the number of a find."""
    for number in range(10_000):
        secret = f'{number:064x}'
        if voyages.outcome(secret, voyage.word, voyage.danger) == wanted:
            return secret


class VoyageCase(TownCase):
    def sailor(self, coins=1000, powers=(10_000,), **purse):
        settler = self.player(coin=coins, **purse)
        confirm_adult(settler.user)
        settler.quibs = [self.quib(settler, power=power) for power in powers]
        return settler

    def ship(self, settler, route='near', **data):
        return Voyage.objects.get(pk=self.act(settler, 'voyage_open', {'route': route, **data})['result']['voyage'])

    def join(self, settler, ship, coins=None, *quibs):
        return self.do(settler, 'voyage_join', voyage=ship.pk, coins=coins, residents=[quib.pk for quib in quibs])

    def refuse(self, text, settler, what, **data):
        with self.assertRaisesMessage(TownError, text):
            self.act(settler, what, data)

    def act(self, settler, what, data):
        return play.act(settler.land, settler.user, what, data)

    def end(self, ship, wanted):
        """Let a ship that sailed come home with this result."""
        ship.refresh_from_db()
        ship.secret = secret_for(ship, wanted)
        ship.save(update_fields=['secret'])
        self.wait(ship.due - self.time)
        ship.refresh_from_db()
        return ship

    def fill_wrecks(self, coins):
        with take_turn(self.land) as turn:
            turn.move('chest', 'wrecks', COIN, coins * SATS)
            turn.note('test')


class SailingTests(VoyageCase):
    def test_alone_to_the_near_isles_and_back(self):
        ann = self.sailor(100)
        self.fill_wrecks(100)
        ship = self.ship(ann, name='Good Hope')
        self.assertFalse(self.join(ann, ship, '50')['result']['sailed'])
        told = self.join(ann, ship, None, ann.quibs[0])
        self.assertTrue(told['result']['sailed'])
        self.assertEqual((told['voyages']['gathering'], told['voyages']['sailing'][0]['left']), ([], 6 * HOUR))
        self.assertEqual(told['me']['residents'][0]['job'], 'voyage')
        ship.refresh_from_db()
        aside = ship.aside
        # 70% of 8/92 of the stake is an average treasure, the largest is 3.2 times that.
        self.assertEqual(aside[COIN], 50 * SATS * 70 * 800 * 32 // (100 * 9200 * 10))
        self.assertEqual((self.has('wrecks'), self.has(ship.owner)), (100 * SATS - aside[COIN], 50 * SATS + aside[COIN]))
        self.end(ship, 2)
        self.assertEqual((ship.status, ship.treasure), (Voyage.BACK, aside))
        self.assertAlmostEqual(self.has(ann), 100 * SATS + aside[COIN], delta=2)
        self.assertEqual(self.has(ann) + self.has('wrecks'), 200 * SATS)
        self.assertEqual([self.has(ship.owner, unit) for unit in SUPPLY], [0] * 4)
        self.assertGreater(self.has(ann, CRYSTAL), 0)
        ann.quibs[0].refresh_from_db()
        self.assertEqual(ann.quibs[0].job, '')

    def test_a_ship_that_fails(self):
        ann = self.sailor(100)
        chest, wild = self.has('chest'), [self.has('wild', good) for good in GOODS]
        ship = self.ship(ann, coins='50', residents=[ann.quibs[0].pk])
        self.end(ship, None)
        self.assertEqual((ship.status, self.has(ann)), (Voyage.LOST, 50 * SATS))
        self.assertEqual((self.has('wrecks'), self.has('chest') - chest, self.has('dues:harbour')), (35 * SATS, 10 * SATS, 5 * SATS))
        self.assertEqual([self.has('wild', good) for good in GOODS], wild)
        ann.quibs[0].refresh_from_db()
        self.assertEqual((ann.quibs[0].status, ann.quibs[0].job, ann.quibs[0].job_data['tired']), ('here', 'voyage', True))
        self.wait(2 * HOUR)
        ann.quibs[0].refresh_from_db()
        self.assertEqual(ann.quibs[0].job, '')

    def test_days_without_a_visit(self):
        ann, bob = self.sailor(1000), self.sailor(1000)
        ship = self.ship(ann, coins='25', residents=[ann.quibs[0].pk])
        other = self.ship(bob, 'misty', coins='80')
        self.wait(9 * 24 * HOUR)
        ship.refresh_from_db()
        # It sailed when nobody looked. What it finds is drawn from a block after somebody did.
        self.assertEqual((ship.status, ship.secret), (Voyage.SAILING, ''))
        self.wait(HOUR)
        ship.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((ship.sailed_at - ship.opened_at, ship.due - ship.sailed_at), (24 * HOUR, 6 * HOUR))
        self.assertIn(ship.status, (Voyage.BACK, Voyage.LOST))
        self.assertEqual((other.status, self.has(bob)), (Voyage.OFF, 1000 * SATS))
        self.assertFalse(Resident.objects.exclude(job='').exists())

    def test_the_due_moment_is_not_early(self):
        ann = self.sailor()
        ship = self.ship(ann, coins='50', residents=[ann.quibs[0].pk])
        self.wait(6 * HOUR - 1)
        ship.refresh_from_db()
        self.assertEqual(ship.status, Voyage.SAILING)
        self.wait(1)
        ship.refresh_from_db()
        self.assertNotEqual(ship.status, Voyage.SAILING)


class CrewTests(VoyageCase):
    def test_too_few_get_everything_back(self):
        ann, bob = self.sailor(500), self.sailor(500)
        ship = self.ship(ann, 'misty', coins='50', residents=[ann.quibs[0].pk])
        self.join(bob, ship, '49.99999999', bob.quibs[0])
        self.wait(24 * HOUR)
        ship.refresh_from_db()
        self.assertEqual((ship.status, self.has(ann), self.has(bob), self.has(ship.owner)), (Voyage.OFF, 500 * SATS, 500 * SATS, 0))
        self.assertFalse(Resident.objects.exclude(job='').exists())
        self.assertEqual(self.see(ann)['voyages']['log'][0]['status'], 'off')

    def test_the_most_for_one_player(self):
        ann, bob, cat = self.sailor(5000), self.sailor(5000), self.sailor(5000)
        reef = self.ship(ann, 'reef')
        self.refuse('You can put 400 more Spark', ann, 'voyage_join', voyage=reef.pk, coins='400.00000001')
        self.join(ann, reef, 300)
        self.refuse('You can put 100 more', ann, 'voyage_join', voyage=reef.pk, coins=101)
        near = self.ship(bob)
        self.join(cat, near, 5)
        self.refuse('You can put 20 more', bob, 'voyage_join', voyage=near.pk, coins=50)
        self.join(bob, near, 20)
        self.refuse('can\'t put more', bob, 'voyage_join', voyage=near.pk, coins=1)

    def test_leaving(self):
        ann, bob = self.sailor(100), self.sailor(100)
        ship = self.ship(ann)
        self.join(ann, ship, 20, ann.quibs[0])
        self.join(bob, ship, 10)
        self.do(ann, 'voyage_leave', voyage=ship.pk)
        self.refuse('not on this ship', ann, 'voyage_leave', voyage=ship.pk)
        ann.quibs[0].refresh_from_db()
        self.assertEqual((self.has(ann), self.has(ship.owner), ann.quibs[0].job), (100 * SATS, 10 * SATS, ''))
        self.do(bob, 'voyage_leave', voyage=ship.pk)
        ship.refresh_from_db()
        self.assertEqual((ship.status, self.has(bob), VoyageCrew.objects.count()), (Voyage.OFF, 100 * SATS, 0))
        self.refuse('already over', ann, 'voyage_join', voyage=ship.pk, coins=1)
        empty = self.ship(ann)
        self.refuse('not on this ship', bob, 'voyage_leave', voyage=empty.pk)
        self.do(ann, 'voyage_leave', voyage=empty.pk)
        self.ship(ann)

    def test_nobody_joins_or_leaves_at_sea(self):
        ann, bob = self.sailor(), self.sailor()
        ship = self.ship(ann, coins=50, residents=[ann.quibs[0].pk])
        for name in ('voyage_join', 'voyage_leave', 'voyage_quote'):
            for who in (ann, bob):
                self.refuse('already sailed', who, name, voyage=ship.pk, coins=1)

    def test_a_large_crew_is_safer(self):
        with take_turn(self.land) as turn:
            found = [voyages.danger_of(turn, 'misty', power) for power in (15_000, 30_000, 45_000, 60_000, 900_000)]
        self.assertEqual(found, [2500, 2500, 1667, 1250, 1250])
        ann = self.sailor(100, (20_000, 6_000))
        ship = self.ship(ann, residents=[ann.quibs[0].pk])
        self.refuse('all the crew that it can use', ann, 'voyage_join', voyage=ship.pk, residents=[ann.quibs[1].pk])

    def test_only_quibs_that_can(self):
        ann, bob = self.sailor(powers=(10_000, 10_000)), self.sailor()
        helper = voyages.Resident.objects.create(land=self.land, settler=ann, status='here', power=2500)
        ship, mine = self.ship(ann), ann.quibs[0]
        self.refuse('seasick', ann, 'voyage_join', voyage=ship.pk, residents=[helper.pk])
        self.refuse('not in your town', ann, 'voyage_join', voyage=ship.pk, residents=[bob.quibs[0].pk])
        self.refuse('Choose which', ann, 'voyage_join', voyage=ship.pk, residents=[mine.pk, mine.pk])
        Resident.objects.filter(pk=mine.pk).update(hold='for_sale')
        self.refuse('for sale until', ann, 'voyage_join', voyage=ship.pk, residents=[mine.pk])
        Resident.objects.filter(pk=mine.pk).update(hold='pledged')
        self.join(ann, ship, None, mine)
        self.refuse('busy', ann, 'voyage_join', voyage=ship.pk, residents=[mine.pk])

    def test_a_quib_that_goes_on_sale(self):
        ann, bob = self.sailor(100, (10_000, 10_000)), self.sailor(100)
        ship = self.ship(ann)
        self.join(bob, ship, 20)
        self.join(ann, ship, None, *ann.quibs)
        # Both are for sale while the ship waits, and stay ashore.
        Resident.objects.filter(settler=ann).update(hold='for_sale')
        self.wait(1)
        self.assertEqual(set(Resident.objects.filter(settler=ann).values_list('job', flat=True)), {''})
        self.join(bob, ship, None, bob.quibs[0])
        self.join(self.sailor(100), ship, 20)
        self.join(self.sailor(100), ship, 10)
        ship.refresh_from_db()
        self.assertEqual((ship.status, ship.crew.count(), ship.danger), (Voyage.SAILING, 3, 800))
        # One that is for sale at sea comes home first, and does not rest.
        Resident.objects.filter(pk=bob.quibs[0].pk).update(hold='for_sale')
        self.wait(HOUR)
        self.assertEqual(Resident.objects.get(pk=bob.quibs[0].pk).job, 'voyage')
        self.end(ship, None)
        at_home = Resident.objects.get(pk=bob.quibs[0].pk)
        self.assertEqual((at_home.job, at_home.hold), ('', 'for_sale'))

    def test_wrong_things(self):
        ann = self.sailor()
        for route in (None, 'moon', 3, [], {}):
            self.refuse('Choose where', ann, 'voyage_open', route=route)
        for name in ('ab', 'x' * 25, '<b>ship', 'a_b', 5, ['x'], 'Zoë\u202e'):
            self.refuse('The name of a ship', ann, 'voyage_open', route='near', name=name)
        ship = self.ship(ann, name='  Two   words ')
        self.assertEqual(ship.name, 'Two words')
        self.refuse('already have a ship', ann, 'voyage_open', route='near')
        for number in (None, str(ship.pk), 1.5, float('nan'), float('inf'), [ship.pk], 10 ** 30, -1, True, {}):
            for name in ('voyage_join', 'voyage_leave', 'voyage_quote'):
                self.refuse('no such ship', ann, name, voyage=number, coins=1)
        for coins in (-1, 'x', 'nan', [1], '1e30', '0.000000001'):
            self.refuse('The amount', ann, 'voyage_join', voyage=ship.pk, coins=coins)
        for coins in (None, 0, '0', '', '0.00'):
            self.refuse('Choose some coins', ann, 'voyage_join', voyage=ship.pk, coins=coins)
        for quibs in ('1', {}, [None], [float('inf')], [[1]], ['1'], [1] * 51, 7):
            self.refuse('Choose which', ann, 'voyage_join', voyage=ship.pk, coins=1, residents=quibs)
        self.refuse('not in your town', ann, 'voyage_join', voyage=ship.pk, residents=[10 ** 30])
        other = self.sailor(land=None)
        elsewhere = self.open_land()
        Voyage.objects.filter(pk=ship.pk).update(land=elsewhere)
        self.refuse('no such ship', other, 'voyage_join', voyage=ship.pk, coins=1)
        self.assertEqual(self.has(ann), 1000 * SATS)

    def test_the_same_thing_twice(self):
        ann = self.sailor(100)
        ship = self.ship(ann)
        for _again in range(2):
            self.do(ann, 'voyage_join', voyage=ship.pk, coins=10, key='once')
        self.assertEqual(self.has(ann), 90 * SATS)

    def test_a_poor_player(self):
        ann = self.sailor(5)
        ship = self.ship(ann)
        self.refuse('You have only 5 Spark', ann, 'voyage_join', voyage=ship.pk, coins=10)
        self.assertFalse(VoyageCrew.objects.exists())


class AdultTests(VoyageCase):
    def test_the_question_and_breaks(self):
        ann = self.player(coin=100)
        quib = self.quib(ann)
        ship = self.ship(ann)
        self.assertFalse(self.see(ann)['voyages']['is_adult'])
        self.refuse('18 or older', ann, 'voyage_join', voyage=ship.pk, coins=1)
        self.refuse('only for adults', ann, 'voyage_adult', yes='yes')
        self.join(ann, ship, None, quib)
        self.assertTrue(self.do(ann, 'voyage_adult', yes=True)['voyages']['is_adult'])
        self.join(ann, ship, 1)
        take_break(ann.user, 'day')
        self.assertIn('break', self.see(ann)['voyages']['break'])
        self.refuse('taking a break', ann, 'voyage_join', voyage=ship.pk, coins=1)
        self.do(ann, 'voyage_leave', voyage=ship.pk)
        self.assertEqual(self.has(ann), 100 * SATS)


class DrawTests(VoyageCase):
    def test_the_secret_stays_secret(self):
        ann, bob = self.sailor(), self.sailor()
        ship = self.ship(ann)

        def told():
            return json.dumps([self.see(), self.see(ann), self.see(bob), list(Event.objects.values_list('data', flat=True))])

        self.join(ann, ship, 50, ann.quibs[0])
        ship.refresh_from_db()
        # A block that nobody has mined yet.
        self.assertEqual((ship.secret, ship.draw_height), ('', self.time // BLOCK + AHEAD))
        self.assertIn(f'"block": {ship.draw_height}', told())
        self.assertNotIn(block_hash(ship.draw_height), told())
        self.wait(6 * HOUR)
        over = self.see()['voyages']['log'][0]
        self.assertEqual(over['secret'], block_hash(ship.draw_height))
        self.assertEqual(sha256(over['list'].encode()).hexdigest(), over['word'])
        self.assertIn(f'player {ann.pk}: 50 coins, 100 crew power', over['list'])
        self.assertEqual(voyages.outcome(over['secret'], over['word'], round(over['danger'] * 100)), over['size'])

    def test_a_called_off_ship_has_no_draw(self):
        ann = self.sailor()
        ship = self.ship(ann, coins=1)
        self.wait(25 * HOUR)
        ship.refresh_from_db()
        self.assertEqual((ship.status, ship.secret, ship.draw_height), (Voyage.OFF, '', None))

    def test_without_the_network_nothing_is_drawn(self):
        ann = self.sailor()
        ship = self.ship(ann)
        with patch('Frontier.draws.look', lambda land: NONE):
            with self.assertRaisesMessage(TownError, 'can\'t be reached'):
                self.join(ann, ship, 50, ann.quibs[0])
            self.do(ann, 'voyage_join', voyage=ship.pk, coins=49, residents=[ann.quibs[0].pk])
            self.wait(25 * HOUR)
            ship.refresh_from_db()
            self.assertEqual(ship.status, Voyage.GATHERING)
        self.wait(1)
        ship.refresh_from_db()
        self.assertEqual(ship.status, Voyage.SAILING)
        with patch('Frontier.draws.look', lambda land: NONE):
            self.wait(9 * HOUR)
            ship.refresh_from_db()
            self.assertEqual(ship.status, Voyage.SAILING)
        self.wait(1)
        ship.refresh_from_db()
        self.assertIn(ship.status, (Voyage.BACK, Voyage.LOST))

    def test_two_ships_never_share_a_treasure(self):
        self.fill_wrecks(10)
        ships, chest = [], self.has('chest')
        for _number in range(3):
            settlers = [self.sailor(1000, (30_000,)) for _one in range(3)]
            ship = self.ship(settlers[0], 'reef')
            for settler, coins in zip(settlers, (400, 400, 200)):
                self.join(settler, ship, coins, settler.quibs[0])
            ship.refresh_from_db()
            ships.append(ship)
        self.assertEqual([ship.aside[COIN] for ship in ships], [5 * SATS, 5 * SATS // 2, 5 * SATS // 4])
        self.assertEqual(self.has('wrecks'), 5 * SATS // 4)
        for ship in ships:
            ship.secret = secret_for(ship, 2)
            ship.save(update_fields=['secret'])
        self.wait(72 * HOUR)
        self.assertLess(self.has('wrecks'), 5 * SATS // 4 + 10)
        self.assertEqual(self.has('chest'), chest)


class NumbersTests(VoyageCase):
    def test_the_finds(self):
        self.assertEqual(sum(chance for chance, _size, _name in voyages.FINDS), 100)
        self.assertEqual(sum(chance * size for chance, size, _name in voyages.FINDS), 100 * voyages.AVERAGE)

    def test_the_average_is_never_above_the_stake(self):
        """With full wrecks and for any crew: at most 100 less what goes to the chest and the harbour."""
        self.fill_wrecks(500_000)
        with take_turn(self.land) as turn:
            sea = voyages._sea(turn)
            for route in voyages.ROUTES:
                goal, need = voyages.goal_of(turn, route), voyages.need_of(turn, route)
                for coins in (goal // 2, goal - 1, goal):
                    for power in (need // 2, need, need * 3 // 2, need * 2, need * 9):
                        danger = voyages.danger_of(turn, route, power)
                        largest = voyages.largest_find(turn, sea, route, coins, power, danger)
                        average = voyages.average_of(coins, danger, largest[COIN]) / coins
                        self.assertLessEqual(average, 1 - Fraction(30 * danger, 100 * 10_000))
                        self.assertAlmostEqual(float(average), 1 - 0.3 * danger / 10_000, places=6)

    def test_what_the_state_says_is_what_the_formula_gives(self):
        self.fill_wrecks(5000)
        routes = {route['key']: route['odds'] for route in self.see()['voyages']['routes']}
        self.assertEqual({key: odds['average'] for key, odds in routes.items()}, {'near': '97.59', 'misty': '92.49', 'reef': '86.49'})
        self.assertEqual({key: odds['danger'] for key, odds in routes.items()}, {'near': 8, 'misty': 25, 'reef': 45})
        self.assertEqual((routes['reef']['most'], routes['near']['finds'][0]['chance']), ('283.27', 50.6))

    def test_goods_are_never_more_than_gathering(self):
        with take_turn(self.land) as turn:
            sea = voyages._sea(turn)
            for route, about in voyages.ROUTES.items():
                for power in (10_000, 80_000, 5_000_000):
                    largest = voyages.largest_find(turn, sea, route, voyages.goal_of(turn, route), power, 800)
                    for good in GOODS:
                        # An average find of a good, against a third of what this crew would bring of it.
                        gathered = sea['wild'][good] * Fraction(self.land.rules[f'gather_{good}']) / 100 * about.hours / 24 * min(
                            1, Fraction(power, 1_000_000))
                        self.assertLessEqual(Fraction(largest[good] * 10, 32), gathered / 3)
                        self.assertLessEqual(largest[good], sea['wild'][good] * about.most_wild)

    def test_a_quote_is_kept(self):
        self.fill_wrecks(100)
        ann, bob = self.sailor(), self.sailor()
        ship = self.ship(ann, coins=20, residents=[ann.quibs[0].pk])
        self.join(self.sailor(), ship, 20)
        found = self.do(bob, 'voyage_quote', voyage=ship.pk, coins=10, residents=[bob.quibs[0].pk])['result']
        self.assertTrue(found['sails'])
        self.assertEqual((found['danger'], found['share'], self.has(bob)), (4, 29, 1000 * SATS))
        self.join(bob, ship, 10, bob.quibs[0])
        self.end(ship, 1)
        self.assertEqual(self.see(bob)['me']['purse'][COIN], str(990 + float(found['results'][1]['coins'])))
        self.assertEqual(self.see(bob)['me']['purse'][CRYSTAL], found['results'][1]['goods'][CRYSTAL])

    def test_a_quote_without_coins(self):
        self.fill_wrecks(100)
        ann = self.sailor()
        ship = self.ship(ann)
        found = self.do(ann, 'voyage_quote', voyage=ship.pk, residents=[ann.quibs[0].pk])['result']
        self.assertEqual((found['sails'], found['share'], found['average_100'], found['stake']), (False, 30, None, '0'))
        self.assertGreater(float(found['results'][0]['coins']), 0)
        self.assertEqual(self.do(ann, 'voyage_quote', voyage=ship.pk)['result']['share'], 0)

    def test_options(self):
        with self.assertRaises(OptionError):
            read({'voyage_to_chest': 60, 'voyage_to_harbour': 41})


class RandomCrewsTests(VoyageCase):
    def test_nothing_is_lost_or_made(self):
        chance = random.Random(7)
        all_coins = [self.has(owner) for owner in ('wrecks', 'dues:harbour', 'chest')]
        sailors = [self.sailor(3000, [chance.randint(5000, 50_000) for _one in range(3)]) for _each in range(5)]
        seen = set()
        for _day in range(30):
            for sailor in chance.sample(sailors, 4):
                try:
                    self.do(sailor, 'voyage_open', route=chance.choice(list(voyages.ROUTES)))
                except TownError:
                    pass
                for ship in Voyage.objects.filter(status=Voyage.GATHERING):
                    try:
                        if chance.random() < .1:
                            self.do(sailor, 'voyage_leave', voyage=ship.pk)
                        else:
                            quibs = [quib.pk for quib in Resident.objects.filter(settler=sailor, job='') if chance.random() < .5]
                            coins = f'{chance.uniform(0.00000001, voyages.goal_of(self.turn(), ship.route) * .4 / SATS):.8f}'
                            self.do(sailor, 'voyage_join', voyage=ship.pk, coins=coins, residents=quibs)
                    except TownError:
                        pass
            self.wait(chance.choice((HOUR, 7 * HOUR, 30 * HOUR)))
            for ship in Voyage.objects.filter(status__in=(Voyage.BACK, Voyage.LOST)).exclude(pk__in=seen):
                seen.add(ship.pk)
                crew = list(ship.crew.all())
                for unit in SUPPLY:
                    self.assertEqual(self.has(ship.owner, unit), 0)
                    given = sum(one.got.get(unit, 0) for one in crew)
                    left = ship.treasure.get(unit, 0) - given
                    self.assertTrue(0 <= left <= 2 * len(crew) + 1, left)
        self.assertGreater(len(seen), 10)
        self.assertEqual({Voyage.BACK, Voyage.LOST} - set(Voyage.objects.values_list('status', flat=True)), set())
        self.wait(10 * 24 * HOUR)
        self.wait(3 * HOUR)
        self.assertFalse(Resident.objects.exclude(job='').exists())
        self.assertEqual(sum(self.has(owner) for owner in ('wrecks', 'dues:harbour', 'chest', *sailors)), sum(all_coins) + 15_000 * SATS)
        self.assertLessEqual(sum(self.has(one) for one in sailors), 3000 * 5 * SATS)

    def turn(self):
        from Frontier.turn import Turn
        return Turn(Land.objects.get(pk=self.land.pk), None, self.time)


