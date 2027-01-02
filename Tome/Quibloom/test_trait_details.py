"""The public Quib page explains gameplay effects without revealing an egg."""
from django.urls import reverse

from . import art, draw, trait_stats
from .test_views import PageTestCase


class TraitDetailsTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.stand_in('views.KuboAPIUploader.download_json', side_effect=ValueError('IPFS is off.'))

    def test_all_visible_traits_display_their_effect_and_the_capped_total(self):
        quib = self.quib(self.garden())
        self.assertEqual(quib.catalogue_version, 2)
        self.client.logout()
        response = self.client.get(reverse('quibloom_quib', args=[quib.pk]))
        self.assertContains(response, 'Traits and care abilities')
        self.assertContains(response, 'Total care bonuses')
        for slot in art.SLOTS:
            item = art.item(quib.traits, slot, version=2)
            if item is None or (slot == 'hat_colour' and not art.takes_colour(quib.traits, version=2)):
                continue
            for effect in trait_stats.describe(trait_stats.item_profile(slot, item)):
                self.assertContains(response, effect)
        for bonus in trait_stats.describe(trait_stats.profile(quib.traits, version=2)):
            self.assertContains(response, bonus)
        self.assertContains(response, art.item(quib.traits, 'scene', version=2)['name'])

    def test_old_quib_keeps_its_traits_without_new_bonuses(self):
        garden = self.garden()
        quib = self.quib(garden)
        quib.commitment = draw.commitment(quib.secret)
        quib.asset = f'PRACTICE#QUIB-{quib.commitment[:8].upper()}'
        quib.draw_block = {}
        rarity, traits = draw.draw(quib.secret, quib.word, quib.asset, draw.chances(garden.rules), version=1)
        quib.catalogue_version, quib.rarity, quib.traits = 1, rarity, traits
        quib.looks_key = draw.looks_key(traits)
        quib.save(update_fields=['catalogue_version', 'rarity', 'traits', 'looks_key', 'commitment', 'asset', 'draw_block'])
        response = self.client.get(reverse('quibloom_quib', args=[quib.pk]))
        self.assertContains(response, '<h2>Traits</h2>', html=True)
        self.assertContains(response, art.item(traits, 'scene', version=1)['name'])
        self.assertNotContains(response, 'Traits and care abilities')
        self.assertNotContains(response, 'Total care bonuses')
        for bonus in trait_stats.describe(trait_stats.profile(traits, version=1)):
            self.assertNotContains(response, bonus)

    def test_egg_does_not_reveal_its_trait_effects(self):
        quib = self.quib(self.garden(), hatched=False)
        self.assertEqual(quib.catalogue_version, 2)
        response = self.client.get(reverse('quibloom_quib', args=[quib.pk]))
        self.assertContains(response, 'Still a surprise')
        self.assertNotContains(response, 'Traits and care abilities')
        self.assertNotContains(response, 'Total care bonuses')
