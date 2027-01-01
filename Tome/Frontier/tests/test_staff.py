"""No quibs in a town but players' own, and town caretakers that the system owns where nobody else has room (staff.py, hire.py)."""
from decimal import Decimal

from Frontier import hire, market, options, staff, wharf
from Frontier.models import BERRY, COIN, EVR, Quibling, Resident, Settler
from Frontier.testing import SATS, TownCase

from .test_daycare import A_DAY, DAY, DaycareCase


class NoHelperTests(TownCase):
    def test_new_towns_have_no_helper_and_start_grown(self):
        chosen = options.read({'start_grown': False, 'helper_power': 50, 'helper_rent_evr': '2', 'helpers_together': 99})
        self.assertEqual((chosen['start_grown'], chosen['helper_power'], chosen['helper_rent_evr'], chosen['helpers_together']), (True, 0, Decimal(0), 10))
        offered = {option.key for option in options.offered()}
        self.assertFalse(offered & {'start_grown', 'helper_power', 'helper_rent_evr', 'helper_rent_days', 'helpers_together'})
        self.assertTrue({'town_staff', 'staff_fund', 'daycare_places'} <= offered)

    def test_older_towns_keep_what_they_stored(self):
        self.assertEqual(options.from_json({})['town_staff'], False)
        self.assertEqual(options.from_json({})['staff_fund'], 0)
        self.assertEqual(options.from_json({'start_grown': False, 'helper_power': 25})['helper_power'], 25)

    def test_nobody_can_rent_the_helper_and_nobody_new_gets_one(self):
        self.assertFalse(hasattr(wharf, 'hire_helper'))
        land = self.open_land(start_grown=True, helper_power=25, helper_rent_evr='0.5')
        self.assertEqual(hire.price(land.rules), 50_000_000)  # what a rent was, for rents paid before
        ann = self.player(land=land)
        self.assertIn('no town helper for rent', hire.why_not_rent(land, ann))
        # In a town from before, with a free helper for everybody, a new player gets none.
        older = self.open_land(helper_power=25)
        ben = self.player(land=older, helper=False)
        self.assertFalse(ben.residents.exists())


class StaffCase(DaycareCase):
    CHOSEN = {'helper_power': 0, 'town_staff': True, 'staff_fund': '0.01'}

    def town_caretakers(self):
        return list(Resident.objects.filter(land=self.land, settler__is_town=True, status=Resident.HERE))

    def meal_cost(self, meals):
        from Frontier.turn import take_turn
        with take_turn(self.land) as turn:
            return market.town_price(self.land, BERRY, staff.meal(turn) * meals)


class FundTests(StaffCase):
    def test_the_admin_sets_a_part_of_the_opening_coins_aside(self):
        fund, chest = self.has('staff'), self.has('chest')
        self.assertGreater(fund, 0)
        self.assertEqual(fund, (fund + chest) // 10_000)  # 0.01%
        self.assertEqual(self.land.events.filter(kind='staff_fund').count(), 1)


class TownCaretakerTests(StaffCase):
    def test_a_town_caretaker_steps_in_and_its_pay_goes_to_the_chest(self):
        ann = self.player(evr=10)
        baby = self.young(ann)
        self.assertEqual(self.town_caretakers(), [])  # nobody waits that has paid
        fund, wild = self.has('staff'), self.has('wild', BERRY)
        cost = self.meal_cost(8)  # 7 to generate it, and its first day
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        [town] = self.town_caretakers()
        self.assertEqual((town.quib_id, town.job, town.settler.is_town, town.power), (None, Resident.NURSE, True, 10_000))
        self.assertEqual(self.kid(baby).caretaker_id, town.pk)
        self.assertEqual(self.kid(baby).price, A_DAY)  # never skilled
        self.assertEqual(self.has('staff'), fund - cost)  # the admin's part pays first
        self.assertGreater(self.has('wild', BERRY), wild)  # the food goes back to the wild
        shown = self.see(ann)['daycare']['caretakers']
        self.assertEqual([(one['name'], one['is_town'], one['is_mine']) for one in shown], [('Town caretaker', True, False)])
        self.assertFalse(Settler.objects.filter(is_town=True, land=self.land).first().user.is_active)
        chest = self.has('chest', EVR)
        self.wait(7 * DAY)
        baby.refresh_from_db()
        self.assertFalse(baby.young)
        self.assertEqual(baby.quib.pet['daycare']['caretaker'], 'town staff')
        self.assertEqual(self.has('chest', EVR), chest + 7 * A_DAY)
        self.assertGreaterEqual(sum(one.data['days'] for one in self.land.events.filter(kind='staff_fed')), 6)
        self.assertEqual(self.town_caretakers(), [])  # nobody left to look after
        self.assertEqual(self.land.events.filter(kind='staff_left').last().data['why'], 'not_needed')

    def test_players_come_first(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        [town] = self.town_caretakers()
        self.wait(DAY)
        nurse = self.caretaker(ben)
        self.assertEqual(self.kid(baby).caretaker_id, nurse.pk)
        self.assertEqual(self.kid(baby).cared, DAY)  # keeps its care
        self.assertEqual(Resident.objects.get(pk=town.pk).status, Resident.GONE)
        self.assertEqual(self.land.events.filter(kind='daycare_handed_over').count(), 1)
        self.wait(6 * DAY)
        self.assertEqual(self.has(ben, EVR), 6 * A_DAY)
        self.assertEqual(self.has('chest', EVR), A_DAY)

    def test_only_as_many_as_it_takes(self):
        ann, ben = self.player(evr=100), self.player(evr=100)
        babies = [(one, self.young(one)) for one in (ann, ann, ben, ben)]
        for owner, baby in babies:
            self.do(owner, 'daycare_pay', resident=baby.pk, days=7)
        self.assertEqual(len(self.town_caretakers()), 2)  # 3 places each
        self.do(ben, 'daycare_home', resident=babies[3][1].pk)
        self.assertEqual(len(self.town_caretakers()), 1)


class MostTests(StaffCase):
    CHOSEN = {'helper_power': 0, 'town_staff': True, 'staff_fund': '0.01', 'staff_most': 1, 'daycare_places': 1}

    def test_no_more_than_the_most(self):
        ann, ben = self.player(evr=100), self.player(evr=100)
        babies = [self.young(ann), self.young(ben)]
        self.do(ann, 'daycare_pay', resident=babies[0].pk, days=7)
        self.do(ben, 'daycare_pay', resident=babies[1].pk, days=7)
        self.assertEqual(len(self.town_caretakers()), 1)
        self.assertEqual(self.kid(babies[1]).status, Quibling.WAITING)


class NothingToPayWithTests(StaffCase):
    CHOSEN = {'helper_power': 0, 'town_staff': True, 'staff_fund': 0}
    is_real = False  # a test empties the chest

    def test_a_town_that_cant_pay_has_no_staff(self):
        ann = self.player(evr=10)
        baby = self.young(ann)
        from Frontier.turn import take_turn
        with take_turn(self.land) as turn:
            turn.move('chest', 'wages', COIN, turn.balance('chest'))
            turn.note('test_empty')
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.assertEqual(self.town_caretakers(), [])
        self.assertEqual(self.kid(baby).status, Quibling.WAITING)

    def test_the_chest_pays_when_there_is_no_fund(self):
        ann = self.player(evr=10)
        baby = self.young(ann)
        chest = self.has('chest')
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.assertEqual(len(self.town_caretakers()), 1)
        hired = self.land.events.get(kind='staff_hired').data
        self.assertEqual(hired['paid_by'], {'chest': hired['coins']})
        self.assertEqual(self.has('chest'), chest - int(Decimal(hired['coins']) * SATS))
