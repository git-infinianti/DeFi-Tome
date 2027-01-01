"""Quibs that work for somebody else for a while, and how they always come back."""
from unittest.mock import patch

from Frontier import deeds, guilds, rentals, wharf, work
from Frontier.clock import DAY, HOUR
from Frontier.models import Event, Lease, Resident
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, plain, take_turn
from Practice.chain import PracticeError


class RentCase(TownCase):
    CHOSEN = {'food_percent': 0}

    def setUp(self):
        super().setUp()
        self.ann, self.ben = self.player('ann', coin=1000, berry=100), self.player('ben', coin=1000)
        self.quib_ = self.quib(self.ann)
        self.number = self.quib_.pk

    def tearDown(self):
        """No quib ever ends with anybody but its owner, and the books of every lease agree with the quib."""
        running = {lease.resident_id: lease for lease in Lease.objects.filter(status=Lease.RUNNING)}
        for one in Resident.objects.filter(quib__isnull=False):
            lease = running.get(one.pk)
            self.assertEqual(one.hold == Resident.RENTED, lease is not None)
            if lease:
                self.assertEqual(one.settler_id, lease.renter_id)
            elif one.pk == self.number and not getattr(self, 'is_sold', False):
                self.assertEqual(one.settler, self.ann)
        super().tearDown()

    def refused(self, sentence, settler, what, /, **data):
        with self.assertRaisesMessage(TownError, sentence):
            self.do(settler, what, **data)

    def offer(self, price='10', share=0, days=14, resident=None):
        return self.do(self.ann, 'rent_offer', resident=resident or self.number, price=price, share=share, days=days)['result']['offer']

    def rent(self, price='10', share=0, days=3):
        lease = self.offer(price, share)
        self.do(self.ben, 'rent_take', offer=lease, days=days)
        return lease

    def now(self):
        return Resident.objects.get(pk=self.number)

    def go(self, settler=None, hours=1, good='timber'):
        return int(float(self.do(settler or self.ben, 'gather', resident=self.number, good=good, hours=hours)['result']['sats']) * SATS + .5)

    def rentals(self, settler=None):
        return self.see(settler)['rentals']


class LifeTests(RentCase):
    def test_a_whole_lease(self):
        self.assertEqual(self.rentals(self.ann)['can_offer'], [self.number])
        offer = self.offer('10.00000001', 30, 5)
        shown = self.rentals(self.ben)['offers'][0]
        self.assertEqual({key: shown[key] for key in ('id', 'player', 'is_mine', 'price', 'share', 'days', 'is_ready')}, {
            'id': offer, 'player': self.ann.pk, 'is_mine': False, 'price': '10.00000001', 'share': 30, 'days': 5, 'is_ready': True})
        self.assertEqual(shown['resident']['id'], self.number)
        chest = self.has('chest')
        after = self.do(self.ben, 'rent_take', offer=offer, days=3)
        self.assertEqual(after['result'], {'resident': self.number, 'paid': '30.00000003'})
        paid = 3 * (10 * SATS + 1)
        self.assertEqual((self.has('chest') - chest, self.has(self.ann), self.has(self.ben)), (
            paid * 5 // 100, 1000 * SATS + paid - paid * 5 // 100, 1000 * SATS - paid))
        self.assertEqual([one['id'] for one in after['me']['residents']], [self.number])
        self.assertEqual(after['rentals']['rented'], [{
            'id': offer, 'resident': self.number, 'player': self.ann.pk, 'price': '10.00000001', 'share': 30, 'days': 3, 'left': 3 * DAY, 'lasts': 3 * DAY}])
        self.assertEqual((after['rentals']['offers'], after['rentals']['can_offer'], after['rentals']['lent']), ([], [], []))
        lent = self.see(self.ann)
        self.assertEqual(lent['me']['residents'], [])
        self.assertEqual((lent['rentals']['rented'], lent['rentals']['can_offer'], lent['rentals']['lent'][0]['can_call_back']), ([], [], False))

        sats = self.go()
        self.wait(HOUR)
        self.do(self.ben, 'collect', resident=self.number)
        part = sats * 30 // 100
        self.assertEqual((self.has(self.ann, 'timber'), self.has(self.ben, 'timber')), (part, sats - part))
        self.assertEqual(self.rentals(self.ann)['lent'][0]['brought'], {'timber': plain(part)})
        self.assertIs(type(Lease.objects.get().brought['timber']), int)
        self.wait(3 * DAY - HOUR - 1)
        self.assertEqual(self.now().settler, self.ben)
        self.wait(1)
        self.assertEqual((self.now().settler, self.now().hold, Lease.objects.get().status), (self.ann, '', Lease.OVER))
        self.assertEqual({one.settler for one in Event.objects.filter(kind='rent_over')}, {self.ann, self.ben})
        self.assertEqual((self.rentals(self.ann)['lent'], self.rentals(self.ben)['rented']), ([], []))
        self.go(self.ann)

    def test_statements_add_up(self):
        self.rent(share=50)
        self.go()
        self.wait(HOUR)
        self.do(self.ben, 'collect_all')
        self.go()
        self.wait(4 * DAY)
        for settler in (self.ann, self.ben):
            with take_turn(self.land, settler) as turn:
                document, _last = wharf._statement(turn, self.land.wares['coin'], SATS, 'x')
            self.assertTrue(wharf.check_statement(document)[0], wharf.check_statement(document)[1])
            kinds = [one[2] for one in document['events']]
            self.assertEqual(kinds[-3:], ['rent_take', 'collect', 'rent_over'])

    def test_rounding_is_down_for_the_owner(self):
        self.rent('0', 33)
        for got in (1, 2, 3, 4, 100, 10_007):
            with take_turn(self.land, self.ben) as turn:
                turn.move('wild', f'trip:{self.number}', 'berry', got)
                before = turn.balance(self.ann.owner, 'berry')
                part = rentals.split(turn, self.now(), 'berry', got)
                self.assertEqual((part, turn.balance(self.ann.owner, 'berry') - before), (got * 33 // 100, got * 33 // 100))
                turn.move(f'trip:{self.number}', 'wild', 'berry', got - part)
                turn.note('test')

    def test_no_artisan_while_rented(self):
        """Its owner asked a price for repairs. Neither the renter nor anybody else can use or change that."""
        self.do(self.ann, 'rune_price', resident=self.number, price='3')
        self.rent()
        self.refused('You only rent this quib', self.ben, 'rune_price', resident=self.number, price='')
        self.assertEqual(self.see(self.ben)['runes']['mine']['artisans'], [])
        with self.assertRaises(TownError):
            self.do(self.ben, 'rune_fund', resident=self.number, size='small', evr='4')
        self.assertEqual(self.now().job, '')

    def test_free_of_coins(self):
        chest = self.has('chest')
        self.rent('', 90)
        self.assertEqual((self.has(self.ben), self.has('chest')), (1000 * SATS, chest))

    def test_rent_pays_debts_first(self):
        # A loan on another quib. Made by the book, with a price of its own.
        other = self.quib(self.ann)
        self.do(self.player('saver', coin=500), 'save', amount='500')
        self.do(self.ann, 'borrow', resident=other.pk, amount='40')
        before = self.has(self.ann)
        self.rent('10', days=2)
        self.assertEqual(self.has(self.ann), before)
        self.assertEqual(float(self.see(self.ann)['lodge']['loans'][0]['owed']), 21)

    def test_a_late_tick_gives_the_same(self):
        self.rent(share=25, days=1)
        sats = self.go()  # too short for the storm of that day
        self.wait(9 * DAY)
        self.assertEqual((self.now().settler, self.now().hold, self.now().job), (self.ann, '', ''))
        self.assertEqual((self.has(self.ann, 'timber'), self.has(self.ben, 'timber')), (sats * 25 // 100, sats - sats * 25 // 100))
        self.assertEqual((self.has(f'trip:{self.number}', 'timber'), work.gathering_power(self.land)), (0, 0))

    def test_called_home(self):
        self.rent(share=50)
        sats = self.go(hours=4)
        self.wait(HOUR)
        self.do(self.ben, 'call_home', resident=self.number)
        self.assertEqual((self.has(self.ann, 'timber'), self.has(self.ben, 'timber')), (sats // 4 // 2, sats // 4 - sats // 4 // 2))
        self.assertEqual(work.gathering_power(self.land), 0)

    def test_collect_all_splits_only_what_is_rented(self):
        own = self.quib(self.ben)
        self.rent(share=50)
        mine = int(float(self.do(self.ben, 'gather', resident=own.pk, good='timber', hours=1)['result']['sats']) * SATS + .5)
        sats = self.go()
        self.wait(HOUR)
        got = self.do(self.ben, 'collect_all')['result']['got']
        self.assertEqual((self.has(self.ann, 'timber'), got), (sats // 2, {'timber': plain(mine + sats - sats // 2)}))

    def test_nothing_due_is_one_query(self):
        self.rent()
        with take_turn(self.land) as turn, self.assertNumQueries(1):
            rentals.tick(turn)

    def test_the_state_needs_few_queries(self):
        for _ in range(3):
            self.offer(resident=self.quib(self.ann).pk)
        self.rent()
        with take_turn(self.land, self.ann) as turn:
            with self.assertNumQueries(4):
                rentals.state(turn)
        with take_turn(self.land) as turn:
            with self.assertNumQueries(1):
                self.assertEqual(len(rentals.state(turn)['offers']), 3)


class RefusedTests(RentCase):
    def test_trips_that_are_too_long(self):
        self.rent(days=1)
        self.wait(DAY - 4 * HOUR + 60)
        self.refused('rented for only 3 hours and 59 minutes more', self.ben, 'gather', resident=self.number, good='berry', hours=4)
        self.assertEqual(self.has(f'trip:{self.number}', 'berry'), 0)
        self.go(hours=1)
        self.wait(HOUR)
        self.do(self.ben, 'collect', resident=self.number)
        self.wait(2 * HOUR - 60)
        self.go(hours=1)  # back at the very moment when its time is up
        self.wait(HOUR)
        self.assertEqual(self.now().settler, self.ann)
        self.assertGreater(self.has(self.ben, 'berry') + self.has(self.ben, 'timber'), 0)

    def test_other_jobs(self):
        self.rent()
        state = self.see(self.ben)
        self.assertEqual((state['watch']['guards']['could'], state['watch']['scouts']['could'], state['lodge']['can_pledge']), ([], [], []))
        self.refused('only gather and salvage', self.ben, 'guard', resident=self.number)
        self.refused('only gather and salvage', self.ben, 'voyage_open', route='near', residents=[self.number])
        ship = self.do(self.ben, 'voyage_open', route='near')['result']['voyage']
        for what in ('voyage_join', 'voyage_quote'):
            self.refused('only gather and salvage', self.ben, what, voyage=ship, residents=[self.number], coins='1')
        with take_turn(self.land) as turn, self.assertRaisesMessage(TownError, 'only gather and salvage'):
            rentals.before_job(turn, self.now(), Resident.SCOUT, self.time + 60)
        self.assertEqual(self.now().job, '')

    def test_it_can_not_be_handed_on(self):
        lease = self.rent()
        self.refused('Its owner decides', self.ben, 'rent_offer', resident=self.number, price='1', days=1)
        self.refused('rented', self.ben, 'borrow', resident=self.number, amount='10')
        self.refused('can\'t be handed on', self.ben, 'give', player=self.ann.pk, what='quib', resident=self.number)
        for what in ('rent_offer', 'gather', 'borrow'):
            self.refused('not in your town', self.ann, what, resident=self.number, price='1', days=1, good='berry', hours=1, amount='10')
        self.refused('faster', self.ann, 'rent_end', offer=lease)
        self.assertIn('rented', wharf.why_not_out(self.now()))

    def test_the_wharf_shows_it_to_both(self):
        self.rent()
        ((here, why),) = wharf.quibs_of(self.ann)
        self.assertEqual((here.pk, 'rented this quib out' in why), (self.number, True))
        ((here, why),) = wharf.quibs_of(self.ben)
        self.assertEqual((here.pk, 'goes back to its owner' in why), (self.number, True))

    def test_a_guild_does_not_count_it(self):
        self.rent()
        with take_turn(self.land, self.ben) as turn:
            people = guilds._people(turn, [self.ann.pk, self.ben.pk])
        self.assertEqual([people[one.pk]['power'] for one in (self.ann, self.ben)], [0, 0])
        self.assertEqual(people[self.ben.pk]['name'], 'Settler without a quib (2)')

    def test_cabins(self):
        for _ in range(3):
            self.quib(self.ben)
        offer = self.offer()
        self.refused('no room', self.ben, 'rent_take', offer=offer, days=1)
        self.assertEqual((self.has(self.ben), self.now().settler), (1000 * SATS, self.ann))
        carl = self.player(coin=100)
        self.do(carl, 'rent_take', offer=offer, days=1)
        # Its place with its owner stays free.
        self.assertEqual((self.see(self.ann)['build']['used'], self.see(carl)['build']['used']), (1, 1))
        for _ in range(2):
            self.quib(self.ann)
        self.assertFalse(self.see(self.ann)['lodge']['has_room'])
        self.wait(DAY)
        self.assertEqual((self.see(self.ann)['build']['used'], self.see(carl)['build']['used']), (3, 0))

    def test_too_little_money(self):
        offer = self.offer('400')
        self.refused('You have only', self.ben, 'rent_take', offer=offer, days=3)
        self.assertEqual(Lease.objects.get().status, Lease.OFFERED)
        self.do(self.ben, 'rent_take', offer=offer, days=2)


class EndTests(RentCase):
    def test_given_back_early_during_a_trip(self):
        lease = self.rent(share=50)
        sats, has = self.go(hours=4), self.has(self.ben)
        self.wait(HOUR)
        self.refused('not rented any more', self.ann, 'rent_return', lease=lease)
        self.do(self.ben, 'rent_return', lease=lease)
        self.assertEqual((self.now().settler, self.now().hold, self.now().job), (self.ann, '', ''))
        self.assertEqual((self.has(self.ann, 'timber'), self.has(self.ben, 'timber'), self.has(self.ben)), (sats // 8, sats // 4 - sats // 8, has))
        self.assertEqual(work.gathering_power(self.land), 0)
        self.refused('not rented any more', self.ben, 'rent_return', lease=lease)
        self.wait(5 * DAY)
        self.assertEqual(Event.objects.filter(kind='rent_over').count(), 0)

    def test_called_back(self):
        lease = self.rent('0', 50, 14)
        self.refused('did nothing', self.ann, 'rent_call_back', lease=lease)
        self.wait(DAY)
        self.go()
        self.wait(2 * DAY - 1)
        self.refused('did nothing', self.ann, 'rent_call_back', lease=lease)
        self.do(self.ben, 'collect', resident=self.number)
        self.assertFalse(self.rentals(self.ann)['lent'][0]['can_call_back'])
        self.wait(HOUR + 1)  # counted from the end of its last trip
        self.assertTrue(self.rentals(self.ann)['lent'][0]['can_call_back'])
        self.refused('not rented any more', self.ben, 'rent_call_back', lease=lease)
        self.do(self.ann, 'rent_call_back', lease=lease)
        self.assertEqual((self.now().settler, self.now().hold), (self.ann, ''))

    def test_a_haul_that_nobody_collects_keeps_nothing(self):
        lease = self.rent('0', 50, 14)
        sats = self.go()
        self.wait(HOUR + 2 * DAY - 1)
        self.refused('did nothing', self.ann, 'rent_call_back', lease=lease)
        self.wait(1)
        self.do(self.ann, 'rent_call_back', lease=lease)
        self.assertEqual((self.now().settler, self.now().job), (self.ann, ''))
        self.assertEqual((self.has(self.ann, 'timber'), self.has(self.ben, 'timber')), (sats // 2, sats - sats // 2))

    def test_other_sites_refuse_to_move_it_out(self):
        """A dishonest site can't write down that a rented quib left."""
        self.rent()
        data = {'resident': self.number, 'was': Resident.HERE, 'is': Resident.LEAVING}
        for who in (self.ann, self.ben, None):
            with self.assertRaises(PracticeError), take_turn(self.land, who) as turn:
                wharf._quib_moves(turn, data)
        self.assertEqual(self.now().status, Resident.HERE)

    def test_trips_that_are_broken_off_keep_nothing(self):
        lease = self.rent('0', 50, 14)
        self.wait(DAY)
        self.go()
        self.do(self.ben, 'call_home', resident=self.number)
        self.wait(DAY)
        self.do(self.ann, 'rent_call_back', lease=lease)

    def test_its_owner_takes_it_out_of_a_paused_town(self):
        lease = self.rent()
        data = {'lease': lease}
        with self.assertRaises(TownError), take_turn(self.land, self.ann) as turn:
            rentals.release(turn, data)
        self.assertTrue(wharf.quibs_of(self.ann)[0][1])
        sats = self.go(hours=4)
        self.wait(HOUR)
        paused = {'status': 'paused'}
        with take_turn(self.land, deed=('status', paused)) as turn:
            deeds.set_status(turn, paused)
        self.land.refresh_from_db()
        ann = self.land.settlers.get(pk=self.ann.pk)
        self.assertEqual(wharf.quibs_of(ann)[0][1], '')
        with self.assertRaises(TownError), take_turn(self.land, self.ben) as turn:
            rentals.release(turn, data)
        with take_turn(self.land, ann, deed=('rent_release', data)) as turn:
            rentals.release(turn, data)
        self.assertEqual((self.now().settler, wharf.why_not_out(self.now())), (self.ann, ''))
        self.assertEqual(self.has(self.ben, 'timber'), sats // 4)

    def test_not_when_it_was_paid_for(self):
        lease = self.rent('0.00000001', 50, 14)
        self.wait(5 * DAY)
        self.refused('paid for', self.ann, 'rent_call_back', lease=lease)
        self.assertFalse(self.rentals(self.ann)['lent'][0]['can_call_back'])


class OfferTests(RentCase):
    def test_a_new_one_replaces_the_old(self):
        first, second = self.offer('10'), self.offer('20')
        self.assertEqual([one['id'] for one in self.rentals()['offers']], [second])
        self.assertEqual(Lease.objects.get(pk=first).status, Lease.WITHDRAWN)
        self.refused('faster', self.ben, 'rent_take', offer=first, days=1)
        self.refused('not your offer', self.ben, 'rent_end', offer=second)
        self.refused('your own', self.ann, 'rent_take', offer=second, days=1)
        self.do(self.ann, 'rent_end', offer=second)
        self.refused('faster', self.ben, 'rent_take', offer=second, days=1)

    def test_while_it_is_busy(self):
        self.go(self.ann)
        offer = self.offer()
        self.assertEqual((self.rentals(self.ben)['offers'], self.rentals()['offers']), ([], []))
        self.assertFalse(self.rentals(self.ann)['offers'][0]['is_ready'])
        self.refused('right now', self.ben, 'rent_take', offer=offer, days=1)
        self.wait(HOUR)
        self.do(self.ann, 'collect', resident=self.number)
        self.assertTrue(self.rentals(self.ben)['offers'][0]['is_ready'])

    def test_while_it_is_security(self):
        offer = self.offer()
        self.do(self.player('saver', coin=500), 'save', amount='500')
        self.do(self.ann, 'borrow', resident=self.number, amount='10')
        self.assertEqual(self.rentals(self.ben)['offers'], [])
        self.assertEqual([one['is_ready'] for one in self.rentals(self.ann)['offers']], [False])
        self.assertEqual(self.rentals(self.ann)['can_offer'], [])
        self.refused('right now', self.ben, 'rent_take', offer=offer, days=1)
        self.refused('security for a loan', self.ann, 'rent_offer', resident=self.number, price='1', days=1)

    def test_when_it_was_sold(self):
        self.is_sold = True
        offer = self.offer()
        self.do(self.player('saver', coin=500), 'save', amount='500')
        self.do(self.ann, 'borrow', resident=self.number, amount='50')
        self.wait(31 * DAY)
        loan = self.see(self.ben)['lodge']['others'][0]
        self.do(self.ben, 'buy_quib', loan=loan['id'], most='200')
        self.assertEqual((self.now().settler, Lease.objects.get(pk=offer).status), (self.ben, Lease.WITHDRAWN))
        self.refused('faster', self.player(coin=100), 'rent_take', offer=offer, days=1)
        self.assertEqual(self.rentals(self.ann)['offers'], [])

    def test_when_it_left(self):
        offer = self.offer()
        for was, now in ((Resident.HERE, Resident.LEAVING), (Resident.LEAVING, Resident.GONE)):
            wharf._move_quib(self.now(), was, now, self.ann)
            self.assertEqual((self.rentals(self.ann)['offers'], self.rentals()['offers']), ([], []))
            with self.assertRaises(TownError):
                self.do(self.ben, 'rent_take', offer=offer, days=1)
        self.assertEqual(Lease.objects.get().status, Lease.WITHDRAWN)

    def test_two_want_it(self):
        offer, carl = self.offer(), self.player(coin=100)
        self.do(self.ben, 'rent_take', offer=offer, days=1)
        self.refused('faster', carl, 'rent_take', offer=offer, days=1)
        self.assertEqual(self.has(carl), 100 * SATS)

    def test_guests_see_only_offers(self):
        self.offer()
        shown = self.rentals()
        self.assertEqual((shown['rented'], shown['lent'], shown['can_offer']), ([], [], []))
        self.assertEqual([one['is_mine'] for one in shown['offers']], [False])

    def test_not_more_than_fit(self):
        with patch.object(rentals, 'MOST_SHOWN', 2):
            mine = self.offer()
            for _ in range(3):
                other = self.player()
                self.do(other, 'rent_offer', resident=self.quib(other).pk, price='1', days=1)
            self.assertEqual(len(self.rentals()['offers']), 2)
            self.assertEqual([one['id'] for one in self.rentals(self.ann)['offers']], [mine + 3, mine])

    def test_the_helper_stays(self):
        dan = self.player(helper=True)
        helper = dan.residents.get()
        self.assertEqual(self.rentals(dan)['can_offer'], [])
        self.refused('belongs to the town', dan, 'rent_offer', resident=helper.pk, price='1', days=1)

    def test_strange_input(self):
        good = {'resident': self.number, 'price': '1', 'share': 10, 'days': 3}
        bad = (True, False, [], {}, [1], 'x', -1, 1.5, 10 ** 30, 1e300, float('nan'), float('inf'), '1; DROP')
        for field in good:
            for value in bad:
                if field == 'price' and value == 1.5:
                    continue
                with self.assertRaises(TownError, msg=(field, value)):
                    self.do(self.ann, 'rent_offer', **{**good, field: value})
        for changed in ({'days': 15}, {'days': 0}, {'days': None}, {'share': 91}, {'price': '', 'share': 0},
                        {'price': '0.000000001'}, {'price': None, 'share': None}):
            with self.assertRaises(TownError, msg=changed):
                self.do(self.ann, 'rent_offer', **{**good, **changed})
        self.assertEqual(Lease.objects.count(), 0)
        offer = self.do(self.ann, 'rent_offer', resident=float(self.number), price='0.0', share=10.0, days=3.0)['result']['offer']
        for value in (*bad, None, 0, 4):
            with self.assertRaises(TownError, msg=value):
                self.do(self.ben, 'rent_take', offer=offer, days=value)
            with self.assertRaises(TownError, msg=value):
                self.do(self.ben, 'rent_take', offer=value if value != offer else 0, days=1)
            for what in ('rent_return', 'rent_call_back', 'rent_end'):
                with self.assertRaises(TownError, msg=value):
                    self.do(self.ben, what, lease=value, offer=value)
        self.do(self.ben, 'rent_take', offer=float(offer), days=1.0)
        self.assertEqual(Lease.objects.get().days, 1)


class StormTests(RentCase):
    def test_a_storm_takes_its_part_before_the_split(self):
        """The storms of the town are real here, so the record comes out again."""
        self.rent('0', 40, 14)
        for _ in range(40):
            sats = self.go(hours=8)
            self.wait(8 * HOUR)
            doing = self.now().job_data
            if 'lost' in doing:
                break
            self.do(self.ben, 'collect', resident=self.number)
        self.assertIn('lost', doing)
        before, left = self.has(self.ann, 'timber'), self.has(f'trip:{self.number}', 'timber')
        self.assertLess(left, sats)
        self.do(self.ben, 'collect', resident=self.number)
        self.assertEqual(self.has(self.ann, 'timber') - before, left * 40 // 100)

    def test_salvage(self):
        self.rent('0', 40, 14)
        for _ in range(13 * 24 * 6):
            self.wait(600)
            storm = self.see(self.ben)['work']['storm']
            if storm and storm['is_on']:
                break
        sent = self.do(self.ben, 'salvage', resident=self.number)['result']
        self.wait(sent['lasts'])
        self.do(self.ben, 'collect', resident=self.number)
        self.assertGreater(self.has(self.ann, sent['good']), 0)


class HungryTests(RentCase):
    CHOSEN = {}

    def test_the_renter_feeds_it(self):
        self.give(self.ben, berry=10_000)
        self.rent('0', 50, 14)
        self.go()
        self.wait(2 * DAY)
        self.do(self.ben, 'collect', resident=self.number)
        weak = self.see(self.ben)['work']['idle'][self.number]['trips']['timber'][1]['haul']
        self.do(self.ben, 'feed', residents='all', days=7)
        self.assertGreater(float(self.see(self.ben)['work']['idle'][self.number]['trips']['timber'][1]['haul']), float(weak) * 1.5)
        self.wait(13 * DAY)
        self.assertEqual(self.now().settler, self.ann)


class HungryOfferTests(RentCase):
    CHOSEN = {}

    def test_it_says_so(self):
        self.offer()
        self.assertFalse(self.rentals(self.ben)['offers'][0]['is_hungry'])
        self.go(self.ann)
        self.wait(2 * DAY)
        self.do(self.ann, 'collect', resident=self.number)
        self.assertTrue(self.rentals(self.ben)['offers'][0]['is_hungry'])
        self.assertTrue(self.rentals()['offers'][0]['is_hungry'])
