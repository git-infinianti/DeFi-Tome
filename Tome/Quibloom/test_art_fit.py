"""Accessory geometry regression tests (the original catalogue stays unchanged)."""
import hashlib
import json
from itertools import product

from django.test import SimpleTestCase

from . import art, art_fit

FORMS = [(kind, form) for kind, forms in art.kinds().items() for form in forms]
COMBOS = (
    dict(hat='tallship', face='roundspecs', neck='scarf', held='moonlamp', back='backbow'),
    dict(hat='headphones', face='starspecs', neck='bell', held='teacup', back='fairywings'),
    dict(hat='beanie', face='beard', neck='bib', held='daisy', back='cape'),
    dict(hat='bubble', face='snorkel', neck='lifebuoy', held='balloon', back='shell'),
)
BASE = dict(coat='moss', eyes='bright', hat_colour='cherry', scene='meadow')


def placement(thing, slot, form):
    shape = art._shapes()['forms'][form]
    return art_fit.place(
        thing, slot, form, shape, art.CANVAS, art.BODY_X, art.BODY_Y,
        len(art._shapes()['mouths'][shape['happy_mouth']]), art._fit,
    )


class FitTest(SimpleTestCase):
    def test_all_catalogue_parts_fit_all_sixteen_forms(self):
        # Dynamic catalogue includes additions without needing new offsets in code.
        for kind, form in FORMS:
            shape = art._shapes()['forms'][form]
            eye_y = art.BODY_Y + shape['face'][0][1]
            eye_right = art.BODY_X + shape['face'][1][0] + (5 if shape['open_eyes'] == 'wide' else 4)
            mouth_x, mouth_y = [a + b for a, b in zip(shape['face'][2], (art.BODY_X, art.BODY_Y))]
            mouth_height = len(art._shapes()['mouths'][shape['happy_mouth']])
            body = {(x + art.BODY_X, y + art.BODY_Y) for y, row in enumerate(shape['rows'])
                    for x, letter in enumerate(row) if letter != '.'}
            touch = body | {(x + dx, y + dy) for x, y in body
                            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))}
            for slot in art.WORN:
                for thing in art.catalogue()[slot]:
                    with self.subTest(thing=thing['id'], form=form, slot=slot):
                        fitted = placement(thing, slot, form)
                        cells = list(fitted.pixels('grid'))
                        self.assertTrue(cells)
                        if thing.get('behind'):
                            self.assertTrue(list(fitted.pixels('behind')))
                        self.assertTrue(all(
                            0 <= x < art.CANVAS and 0 <= y < art.CANVAS and c in thing['palette']
                            for part in ('grid', 'behind') for x, y, c in fitted.pixels(part)
                        ))
                        if slot == 'hat' and thing['anchor'][1] >= len(thing['grid']) - 2:
                            self.assertTrue(all(y < eye_y for _, y, _ in cells))
                        if slot == 'held':
                            self.assertTrue(any((x, y) in touch for x, y, _ in cells))
                            self.assertFalse(any(x < eye_right and eye_y <= y < eye_y + 5 for x, y, _ in cells))
                        if slot == 'neck':
                            self.assertFalse(any(
                                mouth_x <= x < mouth_x + 4 and y < mouth_y + mouth_height - 1
                                for x, y, _ in cells
                            ))

    def test_outfits_remain_visibly_distinct_in_each_slot(self):
        for (kind, form), combo in product(FORMS, COMBOS):
            traits = {**BASE, **combo, 'kind': kind}
            full = art.picture(traits, form, scale=1, scene=False)
            self.assertEqual(full, art.picture(dict(traits), form, scale=1, scene=False))
            for slot in art.WORN:
                with self.subTest(form=form, slot=slot, thing=traits[slot]):
                    simpler = {**traits, slot: ''}
                    self.assertNotEqual(full, art.picture(simpler, form, scale=1, scene=False))

    def test_real_draws_keep_each_worn_slot_visible(self):
        from . import draw

        for level in range(5):
            chances = [100 if n == level else 0 for n in range(5)]
            for example in range(20):
                _, traits = draw.draw('fit regression', str(example), 'QUIB', chances, block={'network': 'testnet', 'tip_height': 100, 'height': 95, 'hash': 'b' * 64})
                for form in art.kinds()[traits['kind']]:
                    full = art.picture(traits, form, scale=1, scene=False)
                    for slot in art.WORN:
                        if traits[slot]:
                            with self.subTest(level=level, form=form, slot=slot, thing=traits[slot]):
                                self.assertNotEqual(
                                    full, art.picture({**traits, slot: ''}, form, scale=1, scene=False),
                                )

    def test_a_helmet_keeps_its_transparent_window_in_front_of_glasses(self):
        traits = {**BASE, 'kind': 'minquib', 'hat': 'bubble', 'face': 'roundspecs'}
        _, over, _ = art._layers(traits, 'minquib')
        helmet = art.item(traits, 'hat')
        hat_layer = art._clear()
        art._fitted_dress(hat_layer, helmet, placement(helmet, 'hat', 'minquib'), None)
        # At least one of the glasses pixels is actually seen through the glass.
        glasses_only = art._layers({**traits, 'hat': ''}, 'minquib')[1]
        glass_over_glasses = [(x, y) for y, row in enumerate(hat_layer) for x, c in enumerate(row)
                              if c and c[3] < 255 and glasses_only[y][x]]
        self.assertTrue(glass_over_glasses)
        for x, y in glass_over_glasses:
            self.assertNotEqual(over[y][x], glasses_only[y][x])

    def test_hats_no_longer_delete_the_uncovered_sprout(self):
        traits = {**BASE, 'kind': 'fernquib', 'hat': 'halo'}
        under, _, _ = art._layers(traits, 'fernquib')
        bare, _, _ = art._layers({**traits, 'hat': ''}, 'fernquib')
        self.assertEqual(under, bare)
        self.assertNotEqual(art._layers(traits, 'fernquib', render_version=1)[0], bare)

    def test_original_renderer_is_byte_identical_to_published_art(self):
        # Fingerprint the v1 PNG and Godot layers for every form, the egg,
        # and four overlapping outfits. This value was generated with the
        # pre-fit renderer, not by rendering the new implementation.
        digest = hashlib.sha256()
        for kind, forms in art.kinds().items():
            for form in ['egg', *forms]:
                for combo in COMBOS:
                    traits = {**BASE, **combo, 'kind': kind}
                    digest.update(art.picture(traits, form, scale=1, render_version=1))
                    digest.update(json.dumps(
                        art.look(traits, form, render_version=1), sort_keys=True, separators=(',', ':'),
                    ).encode())
        self.assertEqual(digest.hexdigest(), 'd21d56d3a0d99183ce9f0ba91dbf7902a2a47f7d489900eb7d00019c9c6e7f7b')

    def test_bare_creatures_and_eggs_do_not_change(self):
        for kind, form in FORMS:
            traits = {**BASE, 'kind': kind}
            self.assertEqual(
                art.look(traits, form), art.look(traits, form, render_version=1),
            )
            for combo in COMBOS:
                self.assertEqual(
                    art.look({**traits, **combo}, 'egg'), art.look(traits, 'egg'),
                )
