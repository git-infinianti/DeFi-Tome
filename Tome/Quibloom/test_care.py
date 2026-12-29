"""Replays what the browser game's own Pet did with the same input.

The first lives were recorded from the phone game, Quibloom 0.6.0. The others have rules that an
admin chose, see games/quibloom/tests/record_care.gd.
"""
import json
from pathlib import Path

from django.test import SimpleTestCase

from .care import BABY, DAY, EVOLVED, GONE, HOUR, Pet

RECORDED = Path(__file__).with_name('fixtures_care.json')
METHODS = {'hatch': 'add_hatch', 'advance': 'advance_to', 'light': 'set_light', 'timer': 'set_night_timer'}
NOON = 1790000000 // DAY * DAY + 12 * HOUR


def baby_at(now, kind='minquib'):
    pet = Pet()
    pet.new_egg(now)
    pet.add_hatch(1.0, now, kind)
    return pet


# Lives are recorded with 7 decimal places. The phone game took steps of a minute, which made its
# care_sum a hair different.
CLOSE = {'care_sum': 2, 'age_seconds': 1e-5, 'neglect_seconds': 1e-5}


class RecordedLivesTests(SimpleTestCase):
    def assertSame(self, expected, actual, key, where):
        if isinstance(expected, float):
            self.assertAlmostEqual(expected, actual, delta=CLOSE.get(key, 1e-6), msg=where)
        else:
            self.assertEqual(expected, actual, where)

    def test_every_step_gives_what_the_original_gave(self):
        """Each recorded step is [what was done, what it returned, the values that changed]."""
        for number, life in enumerate(json.loads(RECORDED.read_text())):
            rules = life.get('rules', [])
            pet, expected = Pet(*rules), {}
            pet.utc_offset = life['utc_offset']
            for index, ((name, *values), returned, changed) in enumerate(life['steps']):
                where = f'life {number}, step {index}: {name}'
                if name == 'reload':
                    pet = Pet.from_dict(json.loads(json.dumps(pet.to_dict())), *rules)
                else:
                    self.assertEqual(getattr(pet, METHODS.get(name, name))(*values), returned, where)
                expected.update(changed)
                actual = pet.to_dict()
                self.assertEqual(actual.keys(), expected.keys())
                for key, value in expected.items():
                    self.assertSame(value, actual[key], key, f'{where}, {key}')


class CarePointsTests(SimpleTestCase):
    def test_one_hour_is_worth_the_average_of_the_needs(self):
        pet = baby_at(NOON)
        pet.advance_to(NOON + HOUR)
        # The average falls from 100 to 89 in this hour.
        self.assertAlmostEqual(pet.care_points, HOUR * 0.945, delta=0.01)

    def test_does_not_depend_on_how_often_somebody_looks(self):
        often, once = baby_at(NOON), baby_at(NOON)
        for second in range(7, 10 * 3600, 7):
            often.advance_to(NOON + second)
        often.advance_to(NOON + 10 * HOUR)
        once.advance_to(NOON + 10 * HOUR)
        self.assertAlmostEqual(often.care_points, once.care_points, delta=0.001)

    def test_poor_care_and_skipped_hours_are_worth_nothing(self):
        pet = baby_at(NOON)
        pet.skip(6 * HOUR)
        self.assertEqual(pet.care_points, 0)
        pet.food = pet.joy = pet.clean = 10.0
        pet.advance_to(NOON + HOUR)
        self.assertEqual(pet.care_points, 0)

    def test_a_pet_that_left_earns_nothing_more(self):
        pet = baby_at(NOON)
        pet.advance_to(NOON + 5 * DAY)
        self.assertEqual(pet.stage, GONE)
        points = pet.care_points
        pet.advance_to(NOON + 6 * DAY)
        self.assertEqual(pet.care_points, points)


class RulesTests(SimpleTestCase):
    def test_an_admin_can_change_the_pace(self):
        pet = Pet(speed_percent=50, grow_hours=2, leave_hours=3)
        pet.add_hatch(1.0, NOON)
        self.assertEqual(pet.advance_to(NOON + HOUR), [])
        self.assertAlmostEqual(pet.food, 93)
        self.assertEqual(pet.advance_to(NOON + 2 * HOUR), ['evolved'])
        pet.food = pet.joy = 0.0
        self.assertEqual(pet.seconds_to_leaving(), 3 * HOUR)
        self.assertEqual(pet.after_skip(3 * HOUR).stage, GONE)
        self.assertEqual(pet.advance_to(NOON + 5 * HOUR), ['left'])


class GrewWellTests(SimpleTestCase):
    def grown(self, care_average):
        pet = baby_at(NOON)
        pet.age_seconds = 71.5 * HOUR
        pet.care_sum = care_average * pet.age_seconds
        self.assertEqual(pet.stage, BABY)
        pet.advance_to(NOON + HOUR)
        self.assertEqual(pet.stage, EVOLVED)
        return pet

    def test_good_care_is_noticed_even_without_any_food(self):
        self.assertTrue(self.grown(60).grew_well)
        self.assertEqual(self.grown(60).form, 'dusquib')

    def test_thin_care_is_not(self):
        self.assertFalse(self.grown(30).grew_well)


class SavedPetTests(SimpleTestCase):
    def test_bad_values_get_safe_ones(self):
        bad = [None, True, 'x', float('nan'), float('inf'), 10 ** 400, -5, [], {}]
        for value in bad:
            for key in Pet().to_dict():
                pet = Pet.from_dict({'stage': 1, key: value})
                pet.advance_to(NOON)
                self.assertEqual(Pet.from_dict(pet.to_dict()).to_dict(), pet.to_dict(), (key, value))
