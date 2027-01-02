"""The daycare: grown quibs raise eggs and babies in 2x + 1 days, for upkeep that goes to their owners (daycare.py)."""
from itertools import count
from unittest.mock import patch

from Frontier import daycare, deeds, residents, wharf
from Frontier.models import BERRY, CRYSTAL, EVR, Quibling, Resident, Settler
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn
from Quibloom import draw
from Quibloom.care import BABY, EGG, EVOLVED, Pet
from Quibloom.models import Garden, Keeper, Quib

HOUR, DAY, MINUTE = 3600, 86_400, 60
# A day for a baby from a game that asks 0.1 EVR a day and takes 3 days: 10% more than 0.3 EVR in all, over 7 days. Rounded up.
A_DAY = 4_714_286
SKILLED_DAY = A_DAY * 3 // 2  # 50% more
_numbers = count(9000)


class DaycareCase(TownCase):
    CHOSEN = {'helper_power': 0}

    def young(self, settler, baby='fernquib', age_hours=0, is_egg=False):
        """An egg or a baby from a game where babies grow up in 72 hours, as wharf.py brings it, once it is in a block."""
        if not Garden.objects.exists():
            self.quib(self.player())  # for the garden
        garden = Garden.objects.first()
        if garden.options.get('upkeep_day') != '0.1':
            garden.options = {**garden.options, 'upkeep_day': '0.1'}
            garden.save(update_fields=['options'])
        keeper = Keeper.objects.get_or_create(garden=garden, user=settler.user)[0]
        number = next(_numbers)
        for salt in count():
            secret = f'{number}-{salt}'.rjust(64, '0')
            _level, traits = draw.draw(secret, 'word', f'ROOT#QUIB-{number:08X}', [100, 0, 0, 0, 0], 0, illustration=True)
            if traits['kind'] == baby:
                break
        pet = Pet(grow_hours=72)
        pet.last_time = 1_000_000.0
        if not is_egg:
            pet.add_hatch(1.0, 1_000_000.0, baby)
            pet.age_seconds = age_hours * HOUR
        quib = Quib.objects.create(
            garden=garden, keeper=keeper, status=Quib.STATUS_OUT, secret=secret, commitment=f'{number:064x}', word='word', rarity=0,
            traits=traits, looks_key=draw.looks_key(traits), asset=f'ROOT#QUIB-{number:08X}', vault=settler.land.pot, pet=pet.to_dict(),
        )
        self.assertEqual(wharf._why_not_in(quib, self.land), '')
        data = {'quib': deeds.quib_facts(quib), 'power': residents.power_of(quib), 'talent': residents.talent_of(quib),
                'young': daycare.young_facts(quib)}
        with take_turn(self.land, settler, deed=('quib_coming', data)) as turn:
            resident = wharf._quib_coming(turn, data)
        self.move(resident, Resident.ARRIVING, Resident.HERE, settler)
        return Resident.objects.get(pk=resident.pk)

    def move(self, resident, was, now, settler):
        data = {'resident': resident.pk, 'was': was, 'is': now}
        with take_turn(self.land, settler, deed=('quib_moves', data)) as turn:
            wharf._quib_moves(turn, data)

    def caretaker(self, settler, form='solquib'):
        quib = self.quib(settler, form=form)
        self.do(settler, 'daycare_care', resident=quib.pk)
        return Resident.objects.get(pk=quib.pk)

    def kid(self, resident):
        return Quibling.objects.get(resident=resident)

    def mine(self, settler):
        return self.see(settler)['daycare']['mine']


class GrowingTests(DaycareCase):
    def test_a_baby_grows_up_in_twice_its_time_and_a_day(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        nurse = self.caretaker(ben)
        self.assertEqual((self.kid(baby).needs, self.kid(baby).base), (7 * DAY, A_DAY))  # 2 x 3 days + 1
        self.assertEqual(self.mine(ann)[0]['status'], 'waiting')
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.assertEqual((self.has(ann, EVR), self.has(self.kid(baby).owner, EVR)), (10 * SATS - 7 * A_DAY, 7 * A_DAY))
        shown = self.mine(ann)[0]
        self.assertEqual((shown['status'], shown['caretaker'], shown['left'], shown['paid_for']), ('cared', nurse.pk, 7 * DAY, 7 * DAY))
        self.wait(3 * DAY)
        self.assertEqual(self.mine(ann)[0]['left'], 4 * DAY)
        self.wait(4 * DAY - MINUTE)
        self.assertTrue(Resident.objects.get(pk=baby.pk).young)
        self.wait(MINUTE)
        baby.refresh_from_db()
        self.assertEqual((baby.young, baby.talent, baby.quib.pet['stage'], baby.quib.pet['form']), (False, BERRY, EVOLVED, 'bloomquib'))
        self.assertEqual(self.has(ben, EVR), 7 * A_DAY)
        self.assertEqual(self.has(ann, EVR), 10 * SATS - 7 * A_DAY)
        self.assertEqual(Resident.objects.get(pk=nurse.pk).raised, 1)
        self.assertEqual(self.mine(ann), [])
        # A grown quib of the town now, ready to work.
        self.do(ann, 'gather', resident=baby.pk, good='berry', hours=1)
        self.assertEqual(self.land.events.filter(kind='daycare_grown').count(), 1)

    def test_an_older_baby_needs_less_and_an_egg_hatches(self):
        ann = self.player(evr=10)
        older = self.young(ann, age_hours=24)
        self.assertEqual(self.kid(older).needs, 5 * DAY)  # 2 x 2 days left + 1
        egg = self.young(ann, baby='rillquib', is_egg=True)
        self.assertEqual((self.kid(egg).baby, self.kid(egg).needs), ('rillquib', 7 * DAY))
        shown = next(one for one in self.see(ann)['me']['residents'] if one['id'] == egg.pk)
        self.assertEqual((shown['form'], shown['young']), ('rillquib', True))
        ben = self.player()
        self.caretaker(ben, form='lunquib')
        self.do(ann, 'daycare_pay', resident=egg.pk, days=7)
        self.wait(7 * DAY)
        egg.refresh_from_db()
        self.assertEqual((egg.young, egg.quib.pet['form'], egg.talent), (False, 'tidequib', CRYSTAL))  # the moon path, like its caretaker
        self.assertEqual(egg.quib.pet['baby'], 'rillquib')

    def test_a_quibling_can_not_work_be_security_or_be_rented(self):
        ann = self.player(evr=10, coin=100)
        baby = self.young(ann)
        for what, data in (('gather', {'good': 'berry', 'hours': 1}), ('guard', {}), ('night_shift', {'hours': 4}), ('daycare_care', {})):
            with self.assertRaises(TownError, msg=what):
                self.do(ann, what, resident=baby.pk, **data)
        with self.assertRaisesMessage(TownError, 'can\'t be rented out'):
            self.do(ann, 'rent_offer', resident=baby.pk, price='1', days=3)
        self.assertEqual(wharf.why_not_out(baby), '')  # but its owner can always take it home


class UpkeepTests(DaycareCase):
    def test_without_a_caretaker_it_waits_and_costs_nothing(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.wait(2 * DAY)
        self.assertEqual((self.kid(baby).status, self.kid(baby).cared, self.has(self.kid(baby).owner, EVR)), ('waiting', 0, 7 * A_DAY))
        nurse = self.caretaker(ben)
        self.assertEqual((self.kid(baby).status, self.kid(baby).caretaker_id), ('cared', nurse.pk))
        self.wait(7 * DAY)
        self.assertFalse(Resident.objects.get(pk=baby.pk).young)

    def test_when_the_upkeep_runs_out_it_goes_home_ungrown_and_keeps_its_care(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=2)
        self.wait(3 * DAY)
        kid = self.kid(baby)
        self.assertEqual((kid.status, kid.cared, self.has(ben, EVR)), ('waiting', 2 * DAY, 2 * A_DAY))
        self.assertEqual(self.land.events.filter(kind='daycare_unpaid').count(), 1)
        self.assertTrue(Resident.objects.get(pk=baby.pk).young)  # nothing is lost
        self.do(ann, 'daycare_pay', resident=baby.pk, days=5)
        self.wait(5 * DAY)
        self.assertFalse(Resident.objects.get(pk=baby.pk).young)
        self.assertEqual(self.has(ben, EVR), 7 * A_DAY)

    def test_a_caretaker_that_stops_hands_its_quiblings_on(self):
        ann, ben, cat = self.player(evr=10), self.player(), self.player()
        baby = self.young(ann)
        first = self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.wait(DAY)
        self.do(ben, 'daycare_stop', resident=first.pk)
        self.assertEqual((self.kid(baby).status, self.has(ben, EVR)), ('waiting', A_DAY))
        self.wait(DAY)  # no care, and nothing to pay
        second = self.caretaker(cat, form='dusquib')
        self.assertEqual(self.kid(baby).caretaker_id, second.pk)
        self.wait(6 * DAY)
        baby.refresh_from_db()
        self.assertEqual((baby.young, baby.quib.pet['form'], self.has(cat, EVR)), (False, 'bramquib', 6 * A_DAY))

    def test_a_caretaker_has_a_few_places(self):
        ann, ben, cat = self.player(evr=20), self.player(), self.player(evr=20)
        babies = [self.young(ann), self.young(ann), self.young(cat), self.young(cat)]
        nurse = self.caretaker(ben)
        for owner, baby in zip((ann, ann, cat, cat), babies):
            self.do(owner, 'daycare_pay', resident=baby.pk, days=7)
        self.assertEqual([self.kid(one).status for one in babies], ['cared'] * 3 + ['waiting'])
        self.assertEqual(self.see(ann)['daycare']['caretakers'][0]['room'], 0)
        with self.assertRaisesMessage(TownError, 'no room'):
            self.do(cat, 'daycare_pay', resident=babies[3].pk, days=1, caretaker=nurse.pk)
        self.wait(7 * DAY)
        self.assertEqual([self.kid(one).status for one in babies], ['grown'] * 3 + ['cared'])  # the fourth got the place that came free

    def test_taking_it_home_gives_back_what_was_not_used(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=4)
        self.wait(DAY)
        result = self.do(ann, 'daycare_home', resident=baby.pk)['result']
        self.assertEqual(result['back'], '0.14142858')
        self.assertEqual((self.has(ann, EVR), self.has(ben, EVR), self.kid(baby).cared), (10 * SATS - A_DAY, A_DAY, DAY))

    def test_leaving_town_gives_back_what_was_not_used(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=4)
        self.wait(DAY)
        self.move(baby, Resident.HERE, Resident.LEAVING, ann)
        self.assertEqual((self.has(ann, EVR), self.has(ben, EVR)), (10 * SATS - A_DAY, A_DAY))
        self.move(baby, Resident.LEAVING, Resident.GONE, ann)
        self.assertEqual(self.kid(baby).status, 'left')


class SkillTests(DaycareCase):
    CHOSEN = {'helper_power': 0, 'daycare_skilled': 1}

    def test_a_skilled_caretaker_costs_more_and_raises_stronger_quibs(self):
        ann, ben = self.player(evr=20), self.player()
        nurse = self.caretaker(ben)
        first, second = self.young(ann), self.young(ann)
        self.assertEqual(self.see(ann)['daycare']['caretakers'][0]['extra'], 0)
        self.do(ann, 'daycare_pay', resident=first.pk, days=7)
        self.wait(7 * DAY)
        power = first.power
        first.refresh_from_db()
        self.assertEqual(first.power, power)  # an unskilled caretaker
        shown = self.see(ann)['daycare']['caretakers'][0]
        self.assertEqual((shown['skill'], shown['extra'], shown['raised']), (100, 50, 1))
        self.do(ann, 'daycare_pay', resident=second.pk, days=7, caretaker=nurse.pk)
        self.wait(7 * DAY)
        power = second.power
        second.refresh_from_db()
        self.assertEqual((second.young, second.power), (False, power + power * 5 // 100))
        self.assertEqual(self.has(ben, EVR), 7 * A_DAY + 7 * SKILLED_DAY)


class StartGrownTests(DaycareCase):
    CHOSEN = {'helper_power': 0, 'start_grown': True}

    def test_a_first_quib_can_grow_up_in_the_daycare(self):
        ben = self.player()
        self.caretaker(ben)
        ann = self.player(evr=10)
        baby = self.young(ann)
        self.assertFalse(Settler.objects.get(pk=ann.pk).started)
        with self.assertRaisesMessage(TownError, 'Raise one to maturity'):
            self.do(ann, 'build', what='cart', level=1)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.wait(7 * DAY)
        self.assertTrue(Settler.objects.get(pk=ann.pk).started)


class NoDaycareTests(DaycareCase):
    CHOSEN = {'helper_power': 0, 'daycare_places': 0}

    def test_a_town_without_a_daycare_takes_no_babies(self):
        ann = self.player()
        self.quib(ann)
        grown = Quib.objects.order_by('-pk').first()
        baby = Quib(garden=grown.garden, pet={'stage': BABY, 'form': 'minquib'}, traits={'kind': 'minquib'})
        self.assertIn('no daycare', wharf._why_not_in(baby, self.land))
        egg = Quib(garden=grown.garden, pet={'stage': EGG, 'form': 'egg'}, traits={'kind': 'minquib'})
        self.assertIn('no daycare', wharf._why_not_in(egg, self.land))
        self.assertEqual(self.see(ann)['daycare'], {'is_open': False})
        with self.assertRaisesMessage(TownError, 'no daycare'):
            self.do(ann, 'daycare_care', resident=ann.residents.first().pk)


class PriceTests(DaycareCase):
    def test_a_little_more_than_raising_it_in_its_game(self):
        rules = self.land.rules
        self.assertEqual(daycare.base_of(rules, 10_000_000, 72 * HOUR, 0) * 7, 33_000_002)  # 0.33 EVR for 0.3 EVR there
        self.assertEqual(daycare.base_of(rules, 10_000_000, 72 * HOUR, 72 * HOUR), 1_000_000)  # nothing left to grow: the least, 0.01 a day
        self.assertEqual(daycare.base_of(rules, 0, 72 * HOUR, 0), 1_000_000)


class RecordTests(DaycareCase):
    def test_the_pet_is_as_after_good_care_in_quibloom(self):
        pet = Pet(grow_hours=72)
        pet.add_hatch(1.0, 5.0, 'rosquib')
        pet.age_seconds = HOUR
        grown = daycare.grown_pet(pet.to_dict(), 'rosquib', 'violquib', 72 * HOUR, 75)
        again = Pet.from_dict(grown, grow_hours=72)
        self.assertEqual((again.stage, again.form, again.age_seconds, again.moon_fed > again.sun_fed), (EVOLVED, 'violquib', 72 * HOUR, True))
        self.assertEqual(round(again.care_sum / again.age_seconds), 75)
        self.assertIn('violquib', grown['collection'])
        # A site that guards the town only knows stage and form.
        self.assertEqual(daycare.grown_pet({'stage': BABY, 'form': 'rosquib'}, 'rosquib', 'violquib', 1, 75), {'stage': EVOLVED, 'form': 'violquib'})

    def test_a_quib_that_grew_up_here_leaves_with_a_new_record(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.wait(7 * DAY)
        quib = Quib.objects.get(pk=baby.quib_id)
        with patch('Frontier.wharf.store_asset_metadata', return_value='bafynew') as stored:
            stats, cid = wharf._grown_record(quib)
        self.assertEqual((cid, stats['form'], stats['pet']['stage']), ('bafynew', 'bloomquib', EVOLVED))
        self.assertEqual(stored.call_args[0][0], stats)
        proof = stats['pet']['daycare']
        nurse = Resident.objects.get(job=Resident.NURSE)
        self.assertEqual((proof['town'], proof['caretaker'], proof['care_seconds'], proof['raised_as']),
                         (self.land.title, nurse.quib.asset, 7 * DAY, 'fernquib'))
        self.assertEqual(self.land.events.get(kind='daycare_grown').at, proof['grown_at'])
        quib.saved, quib.saved_cid = stats, cid
        self.assertEqual(wharf._grown_record(quib), ({}, ''))  # once it has one, it needs no other


class SampleTests(DaycareCase):
    def test_the_game_knows_what_the_daycare_shows(self):
        """games/frontier/tests/samples/daycare.json has the same fields, for the checks of the game."""
        import json
        from django.conf import settings
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=3)
        shown = self.see(ann)['daycare']
        sample = json.loads((settings.BASE_DIR.parent / 'games/frontier/tests/samples/daycare.json').read_text())
        self.assertEqual(set(sample), set(shown))
        self.assertEqual(set(sample['caretakers'][0]), set(shown['caretakers'][0]))
        self.assertEqual(set(sample['mine'][0]), set(shown['mine'][0]))
        resident = next(one for one in self.see(ann)['me']['residents'] if one['id'] == baby.pk)
        self.assertIn('young', resident)
