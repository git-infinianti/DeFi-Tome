"""Every generated look has gameplay effects without rewriting earlier care."""
import copy
import json

from django.db import transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import art, draw, game, options, proof, trait_stats
from .care import HOUR, Pet
from .models import ProofEntry
from .test_game import PlayerMixin, give_quib

NOON = 12 * HOUR + 1800000000 // (24 * HOUR) * 24 * HOUR


def baby_at(now=NOON):
    pet = Pet()
    pet.new_egg(now)
    pet.add_hatch(1, now)
    return pet


class TraitCatalogueTests(SimpleTestCase):
    def test_every_catalogue_entry_has_a_real_effect_including_new_items(self):
        for slot, items in art.catalogue().items():
            for item in items:
                with self.subTest(slot=slot, item=item['id']):
                    value = trait_stats.item_profile(slot, item)
                    self.assertTrue(value and trait_stats.valid(value))
                    self.assertTrue(trait_stats.describe(value))
                    # A rare coat is not inherently better than a common one.
                    self.assertEqual(value, trait_stats.item_profile(slot, {**item, 'level': 4 - item['level']}))
                    self.assertEqual(value, trait_stats.item_profile(slot, dict(item)))

    def test_scenes_have_themed_effects_and_active_colours_count(self):
        orchard = trait_stats.profile({'scene': 'orchard'})
        self.assertGreater(orchard.get(trait_stats.FOOD, 0), 0)
        self.assertGreater(trait_stats.profile({'scene': 'room'}).get(trait_stats.REST, 0), 0)
        for item in art.catalogue()['scene']:
            self.assertIn(item['id'], trait_stats.SCENE_AFFINITY)
            self.assertIn(trait_stats.SCENE_AFFINITY[item['id']], trait_stats.item_profile('scene', item))
        self.assertEqual(trait_stats.SCENE_AFFINITY['northern_lights'], trait_stats.REST)
        self.assertEqual(trait_stats.SCENE_AFFINITY['kitchen_window'], trait_stats.FOOD)
        self.assertEqual(trait_stats.SCENE_AFFINITY['lily_creek'], trait_stats.CLEAN)
        pet = baby_at()
        pet.trait_stats = orchard
        pet.food = 30
        self.assertTrue(pet.feed('sun'))
        self.assertGreater(pet.food, 55)
        tint = {'hat': next(item['id'] for item in art.catalogue()['hat'] if item.get('tintable'))}
        coloured = {**tint, 'hat_colour': 'cherry'}
        self.assertEqual(sum(trait_stats.profile(coloured).values()),
                         sum(trait_stats.profile(tint).values()) + sum(trait_stats.item_profile('hat_colour', art.item(coloured, 'hat_colour')).values()))
        self.assertEqual(trait_stats.profile({'hat_colour': 'cherry'}), {})

    def test_maximum_profile_is_bounded_and_missing_traits_are_safe(self):
        # Select the highest known contribution to one stat in every slot;
        # even such a deliberately lopsided set of traits stays bounded.
        for stat in trait_stats.STATS:
            traits = {}
            for slot, items in art.catalogue().items():
                chosen = max(items, key=lambda item: trait_stats.item_profile(slot, item).get(stat, 0))
                traits[slot] = chosen['id']
            profile = trait_stats.profile(traits)
            self.assertTrue(trait_stats.valid(profile))
            self.assertLessEqual(profile.get(stat, 0), trait_stats.CAP)
        self.assertEqual(trait_stats.profile(None), {})
        self.assertEqual(trait_stats.profile({'coat': 'unknown', 'scene': []}), {})


class TraitSimulationTests(SimpleTestCase):
    def test_actual_care_and_saved_snapshot(self):
        pet = baby_at()
        self.assertNotIn('trait_stats', pet.to_dict())
        values = {'food_gain': 10, 'joy_gain': 8, 'clean_gain': 6, 'play_mess_reduction': 5}
        pet.trait_stats = values.copy()
        pet.food = pet.joy = pet.clean = 40
        self.assertTrue(pet.feed('sun'))
        self.assertTrue(pet.play())
        self.assertAlmostEqual(pet.food, 67.5)
        self.assertAlmostEqual(pet.joy, 61.6)
        self.assertAlmostEqual(pet.clean, 28.6)
        self.assertTrue(pet.wipe())
        self.assertAlmostEqual(pet.clean, 60.4)
        self.assertEqual(Pet.from_dict(json.loads(json.dumps(pet.to_dict()))).trait_stats, values)
        pet.new_egg(NOON)
        self.assertEqual(pet.trait_stats, {})
        self.assertNotIn('trait_stats', pet.to_dict())

    def test_sleep_benefit_respects_light_and_only_applies_when_asleep(self):
        bedtime = NOON + 11 * HOUR
        pet = baby_at(bedtime)
        pet.trait_stats = {'rest_gain': 12}
        pet.rest = 40
        pet.set_light(False)
        pet.advance_to(bedtime + HOUR)
        self.assertAlmostEqual(pet.rest, 53.44)
        pet.set_light(True)
        pet.advance_to(bedtime + 2 * HOUR)
        self.assertAlmostEqual(pet.rest, 53.44)
        day = baby_at()
        day.trait_stats = {'rest_gain': 12}
        day.advance_to(NOON + HOUR)
        self.assertAlmostEqual(day.rest, 95)

    def test_proof_uses_prior_profile_until_explicit_transition(self):
        start = baby_at().to_dict()
        values = options.from_json({})
        middle = NOON + 2 * HOUR
        profile = {'food_gain': 10}
        old = proof.play_care(start, [], middle, values)
        changed = proof.play_care(start, [[middle, 'trait_stats', profile]], middle, values)
        self.assertEqual(old.food, changed.food)
        self.assertEqual(old.care_points, changed.care_points)
        fed_old = proof.play_care(start, [[middle, 'use', 'sun_drop']], middle, values)
        fed_new = proof.play_care(start, [[middle, 'trait_stats', profile], [middle, 'use', 'sun_drop']], middle, values)
        self.assertAlmostEqual(fed_new.food - fed_old.food, 2.5)
        self.assertFalse(proof._same_pet(old.to_dict(), changed.to_dict()))
        self.assertEqual(proof.play_care(start, [], middle, values).to_dict(), old.to_dict())

    def test_malformed_or_excessive_snapshot_and_log_profiles_are_refused(self):
        start, values = baby_at().to_dict(), options.from_json({})
        for malformed in (None, [], {'food_gain': 25}, {'food_gain': True}, {'food_gain': 2.0}, {'reward': 4}, {'food_gain': 0},
                          {'food_gain': 24, 'joy_gain': 24}):
            with self.subTest(profile=malformed):
                self.assertEqual(Pet.from_dict({**start, 'trait_stats': malformed}).trait_stats, {})
                with self.assertRaises(ValueError):
                    proof.play_care({**start, 'trait_stats': malformed}, [], NOON, values)
                with self.assertRaises(ValueError):
                    proof.play_care(start, [[NOON, 'trait_stats', malformed]], NOON, values)


class TraitGameTests(PlayerMixin, TestCase):
    options = {'units': 8}

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.quib_record = give_quib(self.garden, self.user)
        # A known scene ensures this test exercises food gain; any minted look
        # receives its own profile in actual play.
        self.quib_record.traits = {**self.quib_record.traits, 'scene': 'orchard'}
        self.quib_record.save(update_fields=['traits'])
        self.expected = trait_stats.profile(self.quib_record.traits)

    def _state(self):
        return self.client.get(reverse('quibloom_state', args=[self.garden.pk])).json()['state']

    def _post(self, action, **data):
        return self.client.post(reverse('quibloom_act', args=[self.garden.pk]),
                                json.dumps({'action': action, **data}), content_type='application/json').json()

    def test_new_quib_receives_effects_at_hatch_but_not_while_inside_egg(self):
        egg = self._state()
        self.assertNotIn('trait_stats', egg['pet'])
        self.assertEqual(egg['quib']['trait_stats'], {})
        self.assertEqual(egg['quib']['trait_effects'], [])
        hatched = self._post('hatch', utc_offset=0)
        self.assertTrue(hatched['ok'])
        self.assertEqual(hatched['state']['pet']['trait_stats'], self.expected)
        self.assertEqual(hatched['state']['quib']['trait_stats'], self.expected)
        self.assertEqual(hatched['state']['quib']['trait_effects'], trait_stats.describe(self.expected))
        self.wait(hours=3)
        state = self._post('feed', kind='sun')['state']
        self.assertAlmostEqual(state['pet']['food'], 100 - 3 * 14 + 25 * (1 + self.expected[trait_stats.FOOD] / 100))
        invalid = self._post('trait_stats', stats={'food_gain': 24})
        self.assertFalse(invalid['ok'])
        self.assertEqual(invalid['state']['pet']['trait_stats'], self.expected)

    def test_legacy_and_new_quibs_preserve_old_care_and_both_proofs_replay(self):
        # Recreate a genuine v1 draw. Its appearance remains an old catalogue
        # identity and the pet never acquires the new generation's bonuses.
        quib = self.quib_record
        quib.commitment = draw.commitment(quib.secret)
        quib.asset = f'PRACTICE#QUIB-{quib.commitment[:8].upper()}'
        quib.draw_block = {}
        rarity, traits = draw.draw(quib.secret, quib.word, quib.asset, draw.chances(self.garden.rules), version=1)
        quib.catalogue_version = 1
        quib.rarity, quib.traits = rarity, traits
        quib.looks_key = draw.looks_key(traits, version=1)
        quib.save(update_fields=['catalogue_version', 'rarity', 'traits', 'looks_key', 'commitment', 'asset', 'draw_block'])
        hatched = self._post('hatch', utc_offset=0)['state']
        self.assertNotIn('trait_stats', hatched['pet'])
        self.assertEqual(hatched['quib']['trait_stats'], {})
        self.wait(hours=3)
        fed = self._post('feed', kind='sun')['state']
        self.assertAlmostEqual(fed['pet']['food'], 100 - 3 * 14 + 25)
        self.assertNotIn('trait_stats', fed['pet'])
        self.assertFalse(any(line[1] == 'trait_stats' for line in self.keeper().care_log))
        self.take_out()
        first = ProofEntry.objects.filter(kind=ProofEntry.KIND_CARE).get()
        old_record = copy.deepcopy(first.data)
        self.assertNotIn('trait_stats', old_record['pet'])
        self.wait(hours=1)
        fresh = give_quib(self.garden, self.user)
        fresh.traits = {**fresh.traits, 'scene': 'orchard'}
        fresh.save(update_fields=['traits'])
        self.assertEqual(fresh.catalogue_version, 2)
        expected = trait_stats.profile(fresh.traits, version=fresh.catalogue_version)
        self.assertEqual(self._post('hatch', utc_offset=0)['state']['pet']['trait_stats'], expected)
        self.wait(hours=3)
        fed = self._post('feed', kind='sun')['state']
        self.assertAlmostEqual(fed['pet']['food'], 100 - 3 * 14 + 25 * (1 + expected[trait_stats.FOOD] / 100))
        self.wait(hours=1)
        self._state()
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            proof.seal_care(keeper)
            built = proof.build_proof(keeper, game.earned(keeper), 'address')
        ok, findings = proof.check_proof(json.loads(json.dumps(built)))
        self.assertTrue(ok, findings)
        first.refresh_from_db()
        self.assertEqual(first.data, old_record)
