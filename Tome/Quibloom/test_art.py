import json
import struct
import zlib
from itertools import product

from django.test import SimpleTestCase

from . import art

PLAIN = {'kind': 'fernquib', 'coat': 'moss', 'pattern': '', 'eyes': 'bright', 'hat': '', 'hat_colour': '',
         'face': '', 'neck': '', 'held': '', 'back': '', 'scene': 'meadow'}
FORMS = [(kind, form) for kind, forms in art.kinds().items() for form in forms]


def pixels(png):
    """(side, rows of (r, g, b, a)) of one of our own pictures."""
    at, data, side = 8, b'', 0
    while at < len(png):
        size, kind = struct.unpack('>I4s', png[at:at + 8])
        body = png[at + 8:at + 8 + size]
        if struct.unpack('>I', png[at + 8 + size:at + 12 + size])[0] != zlib.crc32(kind + body):
            raise ValueError('broken picture')
        side = struct.unpack('>I', body[:4])[0] if kind == b'IHDR' else side
        data += body if kind == b'IDAT' else b''
        at += size + 12
    raw, line = zlib.decompress(data), side * 4 + 1
    return side, [[tuple(raw[y * line + 1 + x * 4:y * line + 5 + x * 4]) for x in range(side)] for y in range(side)]


class CatalogueTest(SimpleTestCase):
    def test_lists_are_large_and_reach_every_level(self):
        least = {'coat': 40, 'pattern': 16, 'eyes': 12, 'hat': 40, 'hat_colour': 12, 'face': 14, 'neck': 14, 'scene': 16}
        for slot, count in least.items():
            items = art.catalogue()[slot]
            self.assertGreaterEqual(len(items), count, slot)
            self.assertEqual({thing['level'] for thing in items}, {0, 1, 2, 3, 4}, slot)

    def test_ids_and_names_are_unique_and_short(self):
        for slot, items in art.catalogue().items():
            for field in ('id', 'name'):
                found = [thing[field] for thing in items]
                self.assertEqual(len(found), len(set(found)), f'{slot} {field}')
                self.assertTrue(all(found) and max(map(len, found), default=0) <= 40, slot)

    def test_hash_covers_the_lists(self):
        first = art.catalogue_hash()
        self.assertRegex(first, r'^[0-9a-f]{64}$')
        art.catalogue_hash.cache_clear()
        self.assertEqual(art.catalogue_hash(), first)

    def test_wearables_are_well_made(self):
        for slot in art.WORN:
            for thing in art.catalogue()[slot]:
                with self.subTest(slot=slot, thing=thing['id']):
                    wide = {len(row) for part in ('grid', 'behind') for row in thing.get(part, [])}
                    self.assertEqual(len(wide), 1)
                    used = {letter for part in ('grid', 'behind') for row in thing.get(part, []) for letter in row} - {'.'}
                    self.assertLessEqual(used, set(thing['palette']))
                    self.assertLessEqual(set(thing.get('tintable', [])), set('123'))
                    self.assertLessEqual(set(thing.get('shift', {})), {form for _, form in FORMS})


class DrawingTest(SimpleTestCase):
    def test_every_item_draws_on_every_form(self):
        for slot, (kind, form) in product(art.SLOTS, FORMS):
            if slot in ('hat_colour', 'scene'):
                continue
            for thing in art.catalogue()[slot]:
                under, over, tint = art._layers({**PLAIN, 'kind': kind, slot: thing['id']}, form)
                self.assertEqual(len(tint), 5)
                self.assertEqual((len(under), len(over)), (32, 32))

    def test_every_wearable_and_coat_can_be_seen(self):
        for slot in (*art.WORN, 'coat', 'eyes', 'pattern', 'scene'):
            for kind, form in (FORMS if slot in art.WORN else FORMS[:1]):
                bare = art._whole({**PLAIN, 'kind': kind, slot: ''}, form, True)
                seen = {json.dumps(bare)}
                for thing in art.catalogue()[slot]:
                    seen.add(json.dumps(art._whole({**PLAIN, 'kind': kind, slot: thing['id']}, form, True)))
                plain = sum(thing['id'] in ('natural', 'bright') for thing in art.catalogue()[slot])
                self.assertEqual(len(seen), len(art.catalogue()[slot]) + 1 - plain, f'{slot} {form}')

    def test_looks_hold_what_the_game_needs(self):
        for kind, coat in product(art.kinds(), ('natural', 'galaxy', 'opal', 'ghost', 'rainbow')):
            looks = art.looks({**PLAIN, 'kind': kind, 'coat': coat, 'pattern': 'mosaic'})
            self.assertEqual(list(looks), ['egg', *art.kinds()[kind]])
            self.assertEqual(looks, json.loads(json.dumps(looks)))
            for look in looks.values():
                self.assertTrue(all(len(colour) == 6 for colour in look['tint']))
                for part in ('under', 'over'):
                    rows, colours = look[part]['rows'], look[part]['colours']
                    self.assertEqual({len(row) for row in rows} | {len(rows)}, {32})
                    self.assertEqual(set(''.join(rows)) - {'.'}, set(colours))
                    self.assertTrue(all(len(value) in (6, 8) for value in colours.values()))

    def test_layer_with_too_many_colours_still_works(self):
        layer = [[(x * 8, y * 8, 90, 255) for x in range(32)] for y in range(32)]
        made = art._as_layer(layer)
        self.assertLessEqual(len(made['colours']), len(art.LETTERS))
        self.assertEqual({len(row) for row in made['rows']}, {32})

    def test_egg_shows_only_the_coat(self):
        dressed = {slot: art.catalogue()[slot][-1]['id'] for slot in art.SLOTS}
        dressed.update(kind='rosquib', coat='moss')
        self.assertEqual(art.look(dressed, 'egg'), art.look({'coat': 'moss'}, 'egg'))
        self.assertEqual(art.egg_looks(dressed)['egg'], art.looks(dressed)['egg'])

    def test_eyes_stand_out_from_every_coat(self):
        for coat, (kind, form) in product(art.catalogue()['coat'], FORMS):
            body = art._Body({'coat': coat['id'], 'eyes': 'bright'}, form)
            y = body.shape['eyes'][1]
            spot = body.colour_at(12, y) if coat.get('base') else body.own['b']
            apart = abs(art._bright(art._rgb(body.tint()[1])) - art._bright(spot))
            self.assertGreaterEqual(apart, 85, f"{coat['id']} {form}")


class PictureTest(SimpleTestCase):
    def test_picture_is_a_sound_png_and_always_the_same(self):
        first = art.picture(PLAIN, 'fernquib', scale=4)
        side, rows = pixels(first)
        self.assertEqual(side, 128)
        self.assertTrue(all(cell[3] == 255 for row in rows for cell in row))
        self.assertEqual(first, art.picture(dict(PLAIN), 'fernquib', scale=4))

    def test_clear_without_a_scene(self):
        _, rows = pixels(art.picture(PLAIN, 'fernquib', scale=1, scene=False))
        self.assertEqual(rows[0][0][3], 0)

    def test_icon_is_small(self):
        png = art.icon(PLAIN, 'fernquib')
        self.assertEqual(pixels(png)[0], 32)
        self.assertLess(len(png), 5000)


class WordsTest(SimpleTestCase):
    def test_title(self):
        self.assertEqual(art.title({'kind': 'fernquib', 'coat': 'moss'}), 'Moss Fernquib')
        for slot in art.WORN:
            for thing in art.catalogue()[slot]:
                name = art.title({**PLAIN, slot: thing['id']})
                self.assertTrue(name.startswith('Moss Fernquib') and len(name) <= 60, name)

    def test_describe_names_only_what_is_there(self):
        self.assertEqual(art.describe({**PLAIN, 'hat_colour': 'cherry'}),
                         [('Coat', 'Moss', 0), ('Eyes', 'Bright eyes', 0), ('Place', 'Sunny meadow', 0)])

    def test_unknown_ids_are_left_out(self):
        strange = {**PLAIN, 'hat': 'no-such-hat', 'coat': None, 'neck': 7}
        self.assertEqual(art.title(strange), 'Fernquib')
        art.looks(strange)
