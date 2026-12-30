import itertools
from collections import Counter
from unittest.mock import patch

from django.test import SimpleTestCase

from . import art, draw, options
from .rules import RARITIES

CHANCES = [55, 25, 13, 6, 1]


def quibs(number, chances=CHANCES):
    return [draw.draw('5' * 64, f'word {n}', 'PRACTICE#QUIB-1', chances) for n in range(number)]


class DrawTests(SimpleTestCase):
    def test_the_same_input_gives_the_same_quib(self):
        first = draw.draw('a' * 64, 'hello', 'X#Y', CHANCES)
        self.assertEqual(draw.draw('a' * 64, 'hello', 'X#Y', CHANCES), first)
        for other in (('b' * 64, 'hello', 'X#Y'), ('a' * 64, 'hullo', 'X#Y'), ('a' * 64, 'hello', 'X#Z')):
            self.assertNotEqual(draw.draw(*other, CHANCES), first)
        self.assertNotEqual(draw.draw('a' * 64, 'hello', 'X#Y', CHANCES, turn=1), first)

    def test_levels_come_as_often_as_they_should(self):
        found = Counter(level for level, _traits in quibs(4000))
        for level, chance in enumerate(CHANCES):
            expected = 40 * chance
            self.assertLess(abs(found[level] - expected), 4 * (expected * (1 - chance / 100)) ** 0.5, RARITIES[level])

    def test_numbers_are_even(self):
        chance = draw._Chance('test')
        found = Counter(chance.below(7) for _ in range(7000))
        self.assertEqual(sorted(found), list(range(7)))
        self.assertTrue(all(850 < number < 1150 for number in found.values()), found)

    def test_every_quib_has_something_of_its_level_and_nothing_above(self):
        for level in range(5):
            chances = [0] * 5
            chances[level] = 100
            for rarity, traits in quibs(200, chances):
                worn = [art.item(traits, slot)['level'] for slot in draw.ALWAYS + draw.SOMETIMES if traits[slot]]
                self.assertEqual((rarity, max(worn)), (level, level))
                self.assertTrue(all(traits[slot] for slot in draw.ALWAYS))
                fewest, most = draw.HOW_MANY[level]
                self.assertTrue(fewest <= sum(bool(traits[slot]) for slot in draw.SOMETIMES) <= most)
                self.assertEqual(bool(traits['hat_colour']), art.takes_colour(traits))

    def test_face_and_body_can_still_be_seen(self):
        for level in (3, 4):
            chances = [0] * 5
            chances[level] = 100
            for _rarity, traits in quibs(1000, chances):
                self.assertLessEqual(sum(bool(traits[slot]) for slot in ('face', 'neck', 'held', 'back')), 2)
                self.assertFalse(traits['face'] and traits['neck'])
                self.assertLessEqual(sum(
                    art.item(traits, slot)['level'] == 4
                    for slot in ('eyes', 'pattern', 'hat', 'face', 'neck', 'held', 'back') if traits[slot]
                ), 2)

    def test_looks_are_told_apart_by_what_can_be_seen(self):
        traits = {**dict.fromkeys(('kind', *art.SLOTS), ''), 'kind': 'minquib', 'coat': 'moss'}
        self.assertEqual(draw.looks_key(traits), draw.looks_key({**traits, 'hat_colour': 'cherry'}))
        self.assertNotEqual(draw.looks_key(traits), draw.looks_key({**traits, 'coat': 'sand'}))

    def test_there_are_very_many(self):
        numbers = [draw.count(level) for level in range(5)]
        self.assertGreater(numbers[0], 100_000)
        self.assertEqual(numbers, sorted(numbers))

    def test_the_count_is_exact(self):
        """In a small catalogue, all looks can be made one by one."""
        self.compare_counts((0, 0, 1), (0, 1))

    def test_the_count_is_exact_with_the_most_spectacular_things(self):
        self.compare_counts((0, 3, 4), (4,))

    def compare_counts(self, item_levels, levels):
        small = {slot: [{'id': f'{slot}{n}', 'level': level, 'tintable': []} for n, level in enumerate(item_levels)]
                 for slot in (*draw.ALWAYS, *draw.SOMETIMES, 'hat_colour')}

        def takes_colour(traits):
            return any(traits.get(slot) == f'{slot}1' for slot in ('hat', 'face'))
        with patch.object(art, 'catalogue', lambda: small), patch.object(art, 'takes_colour', takes_colour):
            for level in levels:
                looks = set()
                slots = (*draw.ALWAYS, *draw.SOMETIMES)
                ids = [[item for item in small[slot] if item['level'] <= level] + ([None] if slot in draw.SOMETIMES else [])
                       for slot in slots]
                fewest, most = draw.HOW_MANY[level]
                colours = [item['id'] for item in small['hat_colour'] if item['level'] <= level]
                for worn in itertools.product(*ids):
                    things = [item for item in worn if item]
                    if not fewest <= len(things) - len(draw.ALWAYS) <= most or max(i['level'] for i in things) != level:
                        continue
                    on = {slot: item['level'] for slot, item in zip(slots, worn) if item}
                    if sum(slot in on for slot in ('face', 'neck', 'held', 'back')) > 2 or {'face', 'neck'} <= on.keys():
                        continue
                    if sum(high == 4 for slot, high in on.items() if slot not in ('coat', 'scene')) > 2:
                        continue
                    traits = {slot: item['id'] for slot, item in zip(slots, worn) if item}
                    for colour in colours if takes_colour(traits) else ['']:
                        looks.add((*sorted(traits.values()), colour))
                self.assertEqual(draw.count(level), len(looks) * 4)


class CatalogueTests(SimpleTestCase):
    def test_the_lists_are_final(self):
        """Quibs that exist were drawn from exactly these lists. After a change nobody could check their draw anymore."""
        self.assertEqual(art.catalogue_hash(), '8fcbcabba3fc671da27d0d23f9e5edc14173287d34f4a211bd1389aef66e6cd2')


class CheckDrawTests(SimpleTestCase):
    def setUp(self):
        self.secret = draw.new_secret()
        self.asset = f'X#QUIB-{draw.commitment(self.secret)[:8].upper()}'
        self.record = self.drawn(self.asset)

    def drawn(self, asset):
        rarity, traits = draw.draw(self.secret, 'héllo', asset, CHANCES, turn=2)
        return {
            'rarity': rarity, 'traits': traits, 'chances': CHANCES, 'catalogue_hash': art.catalogue_hash(),
            'draw': {'secret': self.secret, 'commitment': draw.commitment(self.secret), 'word': 'héllo', 'turn': 2},
        }

    def test_a_real_draw(self):
        ok, findings = draw.check_draw(self.record, self.asset)
        self.assertTrue(ok, findings)
        self.assertIn('3 draws', findings[3][1])

    def test_the_name_comes_from_the_commitment(self):
        fingerprint = draw.commitment(self.secret)
        later = f'X#QUIB-{fingerprint[16:24].upper()}'
        ok, findings = draw.check_draw(self.drawn(later), later)
        self.assertTrue(ok, findings)
        self.assertIn('part 3', findings[1][1])
        for name in ('X#QUIB-00000000', 'X#Y', f'X#QUIB-{fingerprint[1:9].upper()}', f'X#QUIB-{fingerprint[:7].upper()}'):
            ok, findings = draw.check_draw(self.drawn(name), name)
            self.assertEqual([right for _label, _detail, right in findings], [True, False, True, True], name)

    def test_forged_draws(self):
        drawn = self.record['draw']
        for change in (
            {'rarity': (self.record['rarity'] + 1) % 5}, {'traits': {**self.record['traits'], 'coat': 'x'}},
            {'chances': [0, 0, 0, 0, 100]}, {'chances': [100]}, {'catalogue_hash': 'x'},
            {'draw': {**drawn, 'secret': 'x'}}, {'draw': {**drawn, 'word': 'other'}}, {'draw': {**drawn, 'turn': 0}},
            {'draw': None}, {'chances': None}, {'traits': 5},
        ):
            self.assertFalse(draw.check_draw({**self.record, **change}, self.asset)[0], change)
        self.assertFalse(draw.check_draw(self.record, 'X#QUIB-00000000')[0])
        for junk in (None, [], {}, 'x', 7):
            self.assertFalse(draw.check_draw(junk, None)[0])


class ChanceOptionsTests(SimpleTestCase):
    def read(self, **values):
        return options.read({**options.to_json(options.defaults()), **values}, 0)

    def test_common_is_the_rest(self):
        self.assertEqual(draw.chances(self.read()), CHANCES)
        self.assertEqual(draw.chances(self.read(chance_uncommon='75', chance_rare='25', chance_epic='0', chance_ultra='0')),
                         [0, 75, 25, 0, 0])

    def test_more_than_everything_is_refused(self):
        with self.assertRaises(options.OptionError):
            self.read(chance_uncommon='90')

    def test_a_game_from_before_has_the_usual_chances(self):
        stored = {key: value for key, value in options.to_json(options.defaults()).items() if not key.startswith('chance_')}
        found = options.from_json({**stored, 'free_fees_per_day': 20})
        self.assertEqual(draw.chances(found), CHANCES)
        self.assertEqual(found, options.defaults())

    def test_a_game_from_before_has_no_upkeep(self):
        stored = {key: value for key, value in options.to_json(options.defaults()).items() if not key.startswith('upkeep_')}
        found = options.from_json(stored)
        self.assertEqual([found[f'upkeep_{period}'] for period in ('day', 'week', 'month', 'year')], [0] * 4)
        self.assertEqual((found['upkeep_grace_days'], found['upkeep_in']), (3, 'coin'))

    def test_a_new_game_needs_a_price_for_upkeep(self):
        free = dict.fromkeys(('upkeep_day', 'upkeep_week', 'upkeep_month', 'upkeep_year'), '0')
        self.assertEqual(self.read(**{**free, 'upkeep_week': '5'})['upkeep_week'], 5)
        for wrong in ({}, {'upkeep_day': '0.0001'}, {'upkeep_day': '0.123456789'}):
            with self.assertRaises(options.OptionError):
                self.read(**{**free, **wrong})

    def test_upkeep_is_always_in_evr_in_a_new_game(self):
        found = self.read(upkeep_in='coin', upkeep_day='0.25')
        self.assertEqual((found['upkeep_in'], str(found['upkeep_day'])), ('EVR', '0.25'))
