"""Draws the town map into art/map and writes where everything stands into scripts/map/spots.gd.

    python games/frontier/tools/draw_map.py [preview.png]

There are two sceneries, one for a phone and one for a wide window. Each has a middle in which all places stand, and more
land around it that only larger screens see. The sky is drawn by the game, because it changes with the hour. Everything
that shines after dark is saved once more on its own, as name_lit.png. The same script always gives the same files.
"""
import math
import sys

from draw_sprites import GAME, INK, RAMPS, Sheet, _shard, awning, dot
from Lucky.pixels import blank, mix, paste, put, rgba, write

FOLDER = GAME / 'art' / 'map'
SPOTS = GAME / 'scripts' / 'map' / 'spots.gd'
BAYER = (0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5)
# From the far side to the near one, in the light of day.
GRASS = [rgba(colour) for colour in ('2f7a63', '3a8c69', '479f70', '58b178', '72c583')]
PATH = [rgba(colour) for colour in ('8a6446', 'b98a5c', 'd2a673', 'e6c18c')]


# ---------- Buildings. The feet are at the bottom, in the middle. ----------

def tree(kind='round', size=1.0):
    sheet = Sheet(30, 34)
    if kind == 'pine':
        sheet.fill(sheet.box(14, 28, 16, 33), RAMPS['bark'][1])
        for top, half, low in ((1, 5, 12), (7, 8, 20), (14, 11, 29)):
            sheet.solid(sheet.polygon((15.5, top), (15.5 + half, low - 2), (15.5 + half - 2, low), (15.5 - half + 2, low), (15.5 - half, low - 2)), 'teal' if size < 1 else PINE, steps=(-.35, .15, .6))
    else:
        sheet.fill(sheet.box(13, 24, 16, 33), RAMPS['bark'][1])
        sheet.fill(sheet.box(13, 24, 14, 33), RAMPS['bark'][2])
        cells = sheet.oval(15, 12, 9, 9) | sheet.oval(8.5, 17, 7) | sheet.oval(21.5, 17, 7) | sheet.oval(15, 20, 9, 6.5)
        sheet.solid(cells, LEAF, steps=(-.4, .1, .55))
        for x, y in ((11, 8), (18, 7), (7, 15), (14, 14), (22, 15), (17, 19), (10, 20)):
            sheet.fill([(x, y), (x + 1, y), (x + 2, y + 1)], LEAF[4])
            sheet.fill([(x + 1, y + 2), (x + 2, y + 3), (x + 3, y + 2)], LEAF[1])
    return sheet


LEAF = [rgba(colour) for colour in ('17503f', '277a4e', '3fa35c', '6cc76c', 'a4e688')]
PINE = [rgba(colour) for colour in ('123f42', '1d5f57', '2d8069', '4aa67c', '86d39a')]


def bush(berries=True):
    sheet = Sheet(24, 18)
    sheet.solid(sheet.oval(12, 10, 10, 7) | sheet.oval(6, 12, 5.4) | sheet.oval(18, 12, 5.4), LEAF, steps=(-.4, .1, .55))
    if berries:
        for x, y in ((5, 9), (10, 5), (15, 8), (9, 11), (18, 12), (13, 13)):
            sheet.fill(sheet.box(x, y, x + 1, y + 1), RAMPS['berry'][2])
            sheet.fill([(x, y)], RAMPS['berry'][4])
            sheet.fill([(x + 1, y + 1)], RAMPS['berry'][1])
    return sheet


def lamp():
    sheet = Sheet(9, 22)
    sheet.fill(sheet.box(4, 8, 4, 21), RAMPS['iron'][1])
    sheet.fill(sheet.box(3, 20, 5, 21), RAMPS['iron'][0])
    sheet.fill(sheet.box(2, 2, 6, 8), RAMPS['iron'][0])
    sheet.shine(sheet.box(3, 3, 5, 7), 'ffc24a')
    sheet.shine([(4, 4), (4, 5), (3, 4)], 'fff3c0')
    sheet.fill([(4, 0), (3, 1), (4, 1), (5, 1)], RAMPS['iron'][1])
    return sheet


def cabin():
    sheet = Sheet(50, 48)
    sheet.fill(sheet.box(35, 4, 40, 20), RAMPS['stone'][1])
    sheet.blocks(35, 4, 40, 20, wide=4, high=3)
    sheet.fill(sheet.box(34, 3, 41, 5), RAMPS['stone'][3])
    sheet.planks(8, 24, 42, 44)
    for x in (8, 41):
        for y in range(25, 44, 6):
            sheet.solid(sheet.oval(x + .5, y + 2, 2.6), 'wood')
    sheet.fill(sheet.polygon((25, 9), (41, 25), (41, 29), (9, 29), (9, 25)), RAMPS['wood'][1])
    sheet.planks(16, 18, 34, 28)
    roof = sheet.polygon((25, 3), (49, 25), (49, 30), (43, 30), (25, 13), (7, 30), (1, 30), (1, 25))
    sheet.tiles(roof, 'red', high=3, wide=5)
    sheet.window(23, 20, 4, 5, cross=False)
    sheet.window(13, 32, 7, 6)
    sheet.fill(sheet.box(11, 39, 21, 40), RAMPS['green'][1])
    for x, c in ((12, 'f0487f'), (15, 'ffd061'), (18, 'f0487f'), (20, 'ffffff')):
        sheet.fill([(x, 38), (x + 1, 39)], c)
    sheet.door(29, 31, 8, 44)
    sheet.fill(sheet.box(26, 45, 39, 46), RAMPS['stone'][2])
    sheet.fill(sheet.box(6, 45, 43, 45), RAMPS['stone'][0])
    sheet.fill(sheet.box(27, 45, 38, 45), RAMPS['stone'][3])
    sheet.outline()
    return sheet


def stall(good, cloth):
    sheet = Sheet(42, 42)
    edge, shade, base, lit, _glint = RAMPS['wood']
    sheet.fill(sheet.box(8, 15, 33, 27), '2b1c3f')
    for x in (4, 35):
        sheet.fill(sheet.box(x, 14, x + 2, 39), shade)
        sheet.fill(sheet.box(x, 14, x, 39), lit)
    awning(sheet, 2, 39, 5, 16, cloth, stripe=5 if good == 'timber' else 4)
    sheet.fill(sheet.box(2, 3, 39, 4), RAMPS[cloth][3])
    sheet.planks(4, 29, 37, 39, upright=True, gap=4)
    sheet.fill(sheet.box(2, 27, 39, 28), lit)
    sheet.fill(sheet.box(2, 29, 39, 29), edge)
    if good == 'berry':
        for left in (6, 22):
            sheet.fill(sheet.box(left, 25, left + 13, 27), RAMPS['thatch'][1])
            sheet.fill(sheet.box(left, 25, left + 13, 25), RAMPS['thatch'][3])
            for x, y in ((0, 22), (4, 22), (8, 22), (2, 20), (6, 20)):
                dot(sheet, left + 1 + x, y, 'berry')
    elif good == 'timber':
        for x, y in ((11, 24), (17, 24), (23, 24), (29, 24), (14, 19.6), (20, 19.6), (26, 19.6)):
            sheet.fill(sheet.oval(x, y, 3.2), edge)
            sheet.fill(sheet.oval(x, y, 2.4), lit)
            sheet.fill(sheet.oval(x, y, 1.2), base)
    else:
        for x, top, half in ((10, 20, 2), (15, 17, 2.6), (21, 19, 2.2), (26, 17, 2.8), (32, 20, 2)):
            sheet.solid(sheet.polygon((x, top - 1), (x + half + .6, top + 2.4), (x + half + .6, 27), (x - half - .6, 27), (x - half - .6, top + 2.4)), 'crystal', steps=(-1, -.3, .5), edge=False)
    # The sign on the counter.
    sheet.fill(sheet.box(15, 31, 26, 37), edge)
    sheet.fill(sheet.box(16, 32, 25, 36), RAMPS['plaster'][2])
    sheet.fill(sheet.box(18, 33, 23, 33) | sheet.box(18, 35, 22, 35), RAMPS['bark'][2])
    sheet.outline()
    return sheet


def lodge():
    sheet = Sheet(62, 54)
    sheet.fill(sheet.box(7, 24, 54, 50), RAMPS['plaster'][2])
    sheet.fill(sheet.box(40, 24, 54, 50), RAMPS['plaster'][1])
    for x in range(8, 54):
        if x % 5 == 0:
            sheet.fill([(x, 28 + x % 3), (x + 1, 38 + x % 4)], RAMPS['plaster'][1])
    for x in (7, 19, 41, 53):
        sheet.fill(sheet.box(x, 26, x + 1, 50), RAMPS['bark'][1])
        sheet.fill(sheet.box(x, 26, x, 50), RAMPS['bark'][2])
    sheet.fill(sheet.box(7, 42, 20, 43) | sheet.box(41, 42, 54, 43), RAMPS['bark'][1])
    sheet.tiles(sheet.polygon((13, 7), (48, 7), (60, 25), (60, 28), (1, 28), (1, 25)), 'violet', high=4, wide=5)
    sheet.fill(sheet.polygon((30.5, 10), (43, 24), (43, 50), (18, 50), (18, 24)), RAMPS['plaster'][3])
    sheet.fill(sheet.box(20, 26, 21, 50) | sheet.box(40, 26, 41, 50), RAMPS['bark'][2])
    sheet.tiles(sheet.polygon((30.5, 2), (47, 23), (47, 27), (42, 27), (30.5, 12), (19, 27), (14, 27), (14, 23)), 'violet', high=3, wide=4)
    # The sign: a coin.
    sheet.solid(sheet.oval(30.5, 23, 5.4), 'gold', steps=(-.5, .1, .7))
    sheet.fill(sheet.oval(30.5, 23, 2), RAMPS['gold'][1])
    sheet.fill([(29, 22), (30, 22)], RAMPS['gold'][4])
    for x in (11, 46):
        sheet.window(x, 32, 5, 7)
    sheet.door(26, 33, 10, 50)
    sheet.fill(sheet.box(31, 33, 31, 50), RAMPS['bark'][0])
    for x in (22, 38):
        sheet.shine(sheet.box(x, 33, x + 1, 36), 'ffc24a')
        sheet.fill(sheet.box(x, 32, x + 1, 32), RAMPS['iron'][0])
    for step in range(2):
        sheet.fill(sheet.box(22 - step * 2, 50 + step, 40 + step * 2, 50 + step), RAMPS['stone'][3 - step])
    sheet.fill(sheet.box(6, 51, 17, 51) | sheet.box(44, 51, 55, 51), RAMPS['stone'][1])
    sheet.outline()
    return sheet


def granary():
    sheet = Sheet(42, 50)
    for x, y in ((8, 44), (32, 44)):
        sheet.fill(sheet.box(x, y, x + 2, 48), RAMPS['stone'][1])
    sheet.planks(7, 19, 35, 44, upright=True, gap=4)
    for y in (26, 39):
        sheet.fill(sheet.box(7, y, 35, y + 1), RAMPS['bark'][1])
        sheet.fill(sheet.box(8, y, 34, y), RAMPS['wood'][4])
    roof = sheet.polygon((21, 1), (26, 5), (40, 20), (39, 24), (3, 24), (2, 20), (16, 5))
    sheet.solid(roof, 'thatch', steps=(-.5, 0, .5))
    for x0, x1 in ((17, 7), (19, 14), (22, 22), (24, 29), (26, 36)):
        sheet.line(x0, 6, x1, 22, RAMPS['thatch'][1])
    for y in (10, 16):
        sheet.fill({(x, y + (abs(x - 21) > 8)) for x in range(3, 40)} & roof, RAMPS['thatch'][3])
    sheet.fill(sheet.box(19, 0, 23, 3), RAMPS['bark'][1])
    sheet.window(16, 30, 10, 7, cross=False)
    for x, y in ((16, 33), (20, 33), (23, 34), (18, 31)):
        dot(sheet, x, y, 'gold')
    sheet.fill(sheet.box(15, 37, 26, 38), RAMPS['wood'][0])
    for x, y in ((2, 44), (6, 45), (30, 45), (34, 44), (32, 42)):
        dot(sheet, x, y, 'gold')
    sheet.fill(sheet.box(18, 45, 24, 48), RAMPS['wood'][1])
    sheet.fill(sheet.box(18, 45, 24, 45) | sheet.box(18, 47, 24, 47), RAMPS['wood'][3])
    sheet.outline()
    return sheet


def tower():
    sheet = Sheet(36, 66)
    sheet.solid(sheet.oval(18, 61, 17, 4.6), 'stone', steps=(-.2, .4, .9))
    sheet.blocks(9, 26, 26, 61, wide=6, high=4)
    sheet.fill(sheet.box(6, 22, 29, 26), RAMPS['wood'][1])
    sheet.fill(sheet.box(6, 22, 29, 22), RAMPS['wood'][4])
    sheet.fill(sheet.box(6, 26, 29, 26), RAMPS['wood'][0])
    for x in range(7, 30, 4):
        sheet.fill(sheet.box(x, 17, x, 21), RAMPS['wood'][2])
    sheet.fill(sheet.box(6, 17, 29, 17), RAMPS['wood'][3])
    sheet.shine(sheet.box(11, 12, 24, 16), 'ffc24a')
    sheet.shine(sheet.box(12, 18, 13, 21) | sheet.box(16, 18, 17, 21) | sheet.box(20, 18, 21, 21), 'e08a1e')
    sheet.shine(sheet.oval(18, 14.5, 3.4), 'fff8d6')
    sheet.fill(sheet.box(9, 11, 10, 21) | sheet.box(25, 11, 26, 21), RAMPS['bark'][1])
    sheet.tiles(sheet.polygon((18, 1), (31, 10), (31, 13), (5, 13), (5, 10)), 'slate')
    sheet.fill(sheet.box(17, 0, 18, 3), 'ffd36b')
    sheet.window(16, 33, 4, 6, '3d3862', cross=False)
    sheet.window(16, 44, 4, 6, '3d3862', cross=False)
    sheet.door(14, 54, 8, 62)
    sheet.outline()
    return sheet


def guildhall():
    sheet = Sheet(64, 58)
    sheet.blocks(10, 28, 53, 54, wide=7, high=4)
    for left in (2, 49):
        sheet.blocks(left, 18, left + 12, 54, wide=5, high=4)
        for dx in (0, 1, 2, 5, 6, 7, 10, 11, 12):
            sheet.fill([(left + dx, 15), (left + dx, 16), (left + dx, 17)], RAMPS['stone'][3 if left < 20 else 2])
        sheet.fill(sheet.box(left, 18, left + 12, 18), RAMPS['stone'][4])
        sheet.window(left + 4, 25, 5, 7, '3d3862', cross=False)
        sheet.window(left + 4, 38, 5, 6, '3d3862', cross=False)
    sheet.tiles(sheet.polygon((31.5, 10), (50, 27), (50, 31), (13, 31), (13, 27)), 'teal', high=4, wide=5)
    sheet.fill(sheet.box(31, 1, 31, 12), RAMPS['bark'][2])
    sheet.solid(sheet.polygon((32, 1), (44, 2.5), (41, 5), (44, 8.4), (32, 8.4)), 'gold', steps=(-.6, 0, .6))
    sheet.door(25, 38, 13, 54)
    sheet.fill(sheet.box(31, 38, 31, 54), RAMPS['bark'][0])
    for left in (17, 41):
        cells = sheet.polygon((left, 33), (left + 6, 33), (left + 6, 47), (left + 3, 44.4), (left, 47))
        sheet.solid(cells, 'berry', steps=(-.7, .1, .8))
        sheet.fill([(left + 2, 37), (left + 3, 36), (left + 3, 37), (left + 3, 38), (left + 4, 37)], 'ffd36b')
    sheet.fill(sheet.box(21, 55, 42, 55), RAMPS['stone'][3])
    sheet.fill(sheet.box(2, 55, 20, 55) | sheet.box(43, 55, 61, 55), RAMPS['stone'][0])
    sheet.outline()
    return sheet


def caves():
    sheet = Sheet(66, 50)
    hill = sheet.polygon((3, 48), (5, 32), (13, 24), (17, 12), (26, 5), (36, 3), (45, 10), (53, 17), (58, 30), (63, 38), (64, 48))
    sheet.solid(hill, 'stone', steps=(-.35, .1, .55))
    for x0, y0, x1, y1 in ((17, 14, 21, 24), (26, 6, 28, 14), (45, 11, 42, 20), (53, 19, 50, 32), (9, 30, 13, 38), (58, 32, 56, 42), (36, 4, 38, 10)):
        sheet.line(x0, y0, x1, y1, RAMPS['stone'][1])
        sheet.line(x0 - 1, y0 + 1, x1 - 1, y1, RAMPS['stone'][3])
    for x, y in ((14, 25), (24, 7), (47, 13), (6, 33)):
        sheet.fill(sheet.oval(x + 3, y, 5, 2) & hill, LEAF[2])
        sheet.fill(sheet.oval(x + 2, y - 1, 3, 1) & hill, LEAF[3])
    mouth = sheet.oval(33, 34, 13, 15) & sheet.box(0, 0, 65, 48)
    sheet.fill({(x + dx, y + dy) for x, y in mouth for dx in (-1, 0, 1) for dy in (-1, 0)} & sheet.box(0, 0, 65, 48), RAMPS['stone'][0])
    sheet.fill(mouth, '17122e')
    sheet.fill(sheet.oval(33, 40, 9, 9) & mouth, '2a2058')
    sheet.shine(sheet.oval(33, 44, 6, 5) & mouth, '4d3fb0')
    for x, top, half, ramp in ((26, 36, 2.6, 'crystal'), (33, 30, 3.8, 'crystal'), (40, 37, 2.6, 'water'), (8, 39, 2.2, 'crystal'), (56, 40, 2.4, 'water')):
        before = [row[:] for row in sheet.rows]
        _shard(sheet, x, top, 48, half, 0, ramp)
        for y, row in enumerate(sheet.rows):
            for column, colour in enumerate(row):
                if colour != before[y][column]:
                    sheet.lamps[y][column] = mix(colour, rgba('8a7cf0'), 25)
    sheet.outline()
    return sheet


def wood():
    """Tall trees around a stack of logs."""
    sheet = Sheet(68, 50)
    for name, left, top in (('pine', -4, 1), ('round', 10, -2), ('pine', 27, -1), ('round', 41, 2), ('pine', 0, 14), ('round', 40, 15)):
        paste(sheet.rows, tree(name).rows, left, top)
    for x, y in ((22, 43.6), (30, 43.6), (38, 43.6), (26, 37), (34, 37)):
        sheet.solid(sheet.oval(x + 4, y - 1, 4.2) | sheet.oval(x + 2, y - .5, 4.2), 'bark', steps=(-.4, .2, .6))
        sheet.fill(sheet.oval(x, y, 4.2), RAMPS['wood'][0])
        sheet.fill(sheet.oval(x, y, 3.4), RAMPS['wood'][3])
        sheet.fill(sheet.oval(x, y, 2.3) - sheet.oval(x, y, 1.5), RAMPS['wood'][2])
        sheet.fill([(int(x), int(y))], RAMPS['wood'][1])
    sheet.fill(sheet.box(50, 45, 57, 48), RAMPS['wood'][2])
    sheet.fill(sheet.box(50, 44, 57, 45), RAMPS['wood'][4])
    sheet.line(53, 43, 58, 36, RAMPS['bark'][2])
    sheet.fill(sheet.polygon((56, 34), (60, 36), (60, 41), (56, 38)), RAMPS['stone'][3])
    sheet.outline()
    return sheet


def meadow():
    """Berry bushes in rows, behind a fence."""
    sheet = Sheet(72, 38)
    for left, top in ((2, 1), (24, -1), (46, 1), (12, 10), (36, 10), (-6, 13), (54, 13)):
        paste(sheet.rows, bush().rows, left, top)
    for x in range(1, 71, 10):
        sheet.fill(sheet.box(x, 25, x + 2, 36), RAMPS['wood'][2])
        sheet.fill(sheet.box(x, 25, x, 36), RAMPS['wood'][4])
        sheet.fill([(x + 1, 24)], RAMPS['wood'][3])
    for y in (28, 32):
        for x in range(1, 71):
            if (x - 1) % 10 > 2:
                sheet.fill([(x, y)], RAMPS['wood'][3])
                sheet.fill([(x, y + 1)], RAMPS['wood'][1])
    # A full basket.
    sheet.fill(sheet.polygon((28, 29), (44, 29), (41, 37), (31, 37)), RAMPS['thatch'][1])
    sheet.fill(sheet.polygon((28, 29), (44, 29), (43.4, 31), (28.6, 31)), RAMPS['thatch'][3])
    for y in (33, 35):
        sheet.fill([(x, y) for x in range(31, 42, 2)], RAMPS['thatch'][3])
    for x, y in ((29, 26), (33, 26), (37, 26), (40, 26), (31, 24), (35, 24), (38, 24)):
        dot(sheet, x, y, 'berry')
    sheet.outline()
    return sheet


def harbour():
    """A lighthouse and a pier, over water."""
    sheet = Sheet(66, 52)
    sheet.solid(sheet.oval(17, 41, 15, 5), 'stone', steps=(-.2, .4, .9))
    for y in range(17, 40):
        half = 6 + (y - 17) // 7
        ramp = RAMPS['berry' if (y - 17) // 7 % 2 else 'white']
        for x in range(17 - half, 17 + half):
            tone = 0 if x in (17 - half, 16 + half) else 1 if x > 19 else 4 if x < 15 - half / 3 else 3 if ramp is RAMPS['white'] else 2
            sheet.fill([(x, y)], ramp[tone])
    sheet.fill(sheet.box(8, 15, 25, 17), RAMPS['slate'][1])
    sheet.fill(sheet.box(8, 15, 25, 15), RAMPS['slate'][3])
    sheet.shine(sheet.box(12, 8, 21, 14), 'ffc24a')
    sheet.shine(sheet.oval(17, 11, 3), 'ffffff')
    sheet.fill(sheet.box(11, 8, 11, 14) | sheet.box(22, 8, 22, 14), RAMPS['slate'][0])
    sheet.solid(sheet.polygon((17, 0), (26, 8), (8, 8)), 'slate', steps=(-.4, .1, .6))
    sheet.window(15, 22, 4, 4, '7a1240', cross=False)
    sheet.door(14, 33, 6, 40)
    # The pier.
    for x in (31, 42, 53, 61):
        sheet.fill(sheet.box(x, 38, x + 2, 49), RAMPS['bark'][1])
        sheet.fill(sheet.box(x, 38, x, 49), RAMPS['bark'][2])
    sheet.fill(sheet.box(24, 37, 64, 42), RAMPS['wood'][2])
    for x in range(24, 65, 4):
        sheet.fill(sheet.box(x, 37, x, 42), RAMPS['wood'][1])
    sheet.fill(sheet.box(24, 37, 64, 37), RAMPS['wood'][4])
    sheet.fill(sheet.box(24, 43, 64, 43), RAMPS['wood'][0])
    sheet.solid(sheet.box(33, 28, 41, 37), 'wood', steps=(-.6, .1, .7))
    sheet.line(34, 29, 40, 36, RAMPS['wood'][0])
    sheet.line(40, 29, 34, 36, RAMPS['wood'][0])
    sheet.solid(sheet.oval(47, 33, 3.8, 4.8), 'bark')
    sheet.fill(sheet.box(43, 31, 50, 31) | sheet.box(43, 35, 50, 35), RAMPS['stone'][2])
    sheet.outline()
    return sheet


def ship():
    from draw_sprites import _boat
    sheet = Sheet(36, 34)
    _boat(sheet)
    sheet.outline()
    return sheet


def cloud():
    sheet = Sheet(56, 20)
    cells = sheet.oval(14, 13, 11, 6) | sheet.oval(27, 9, 11, 8) | sheet.oval(41, 12, 12, 7) | sheet.box(6, 13, 49, 18, 2)
    sheet.solid(cells, 'white', steps=(-.45, .05, .5), edge=False)
    return sheet


def bridge():
    sheet = Sheet(26, 14)
    for x in range(26):
        up = round(2.4 * math.sin(math.pi * x / 25))
        for y in range(5 - up, 12 - up):
            sheet.fill([(x, y)], RAMPS['wood'][1 if x % 4 == 3 else 3 if y == 5 - up else 2])
        sheet.fill([(x, 12 - up)], RAMPS['wood'][0])
        sheet.fill([(x, 9 - up)] if x % 2 else [], RAMPS['wood'][2])
        sheet.fill([(x, 2 - up + 1)] if x not in (0, 25) else [], RAMPS['wood'][4])
        if x % 6 == 1:
            sheet.fill(sheet.box(x, 2 - up, x, 6 - up), RAMPS['wood'][3])
    sheet.outline()
    return sheet


BUILDINGS = {
    'cabin': cabin, 'stall_berry': lambda: stall('berry', 'berry'), 'stall_timber': lambda: stall('timber', 'green'),
    'stall_crystal': lambda: stall('crystal', 'violet'), 'lodge': lodge, 'granary': granary, 'tower': tower, 'guildhall': guildhall,
    'caves': caves, 'wood': wood, 'meadow': meadow, 'harbour': harbour, 'ship': ship, 'cloud': cloud, 'lamp': lamp,
}

# ---------- Where everything is, counted from the middle at the top ----------

TALL = {
    'full': (320, 300), 'safe': (200, 248), 'top': 54,
    'places': {
        'caves': (-66, 90), 'tower': (-6, 92), 'wood': (66, 90), 'lodge': (-66, 143), 'granary': (-6, 143), 'guildhall': (66, 143),
        'stall_berry': (-77, 192), 'stall_timber': (-33, 192), 'stall_crystal': (11, 192), 'cabin': (73, 192), 'meadow': (-60, 236),
        'harbour': (70, 240),
    },
    'ship': (110, 235),
    'river': ((26, 50), (29, 70), (24, 92), (28, 112), (27, 140), (36, 160), (40, 185), (38, 205), (46, 222), (70, 236)),
    'sea': lambda x, y: ((x - 118) / 104) ** 2 + ((y - 274) / 58) ** 2 < 1,
    'nodes': (
        (-66, 101), (-30, 103), (-4, 104), (58, 103), (-66, 154), (-31, 153), (-4, 155), (14, 154), (54, 155), (70, 156), (-70, 203), (-34, 204),
        (4, 204), (28, 200), (54, 204), (76, 205), (-8, 220), (28, 176),
    ),
    'links': ((0, 1), (1, 2), (2, 3), (1, 5), (4, 5), (5, 6), (6, 7), (7, 8), (8, 9), (7, 17), (17, 13), (10, 11), (11, 12), (12, 13), (13, 14), (14, 15), (12, 16)),
    'bridges': ((27, 103), (30, 154), (40, 203)),
    'lamps': ((-34, 146), (18, 146), (-98, 197), (34, 188), (98, 198), (-20, 226), (-36, 94), (94, 150)),
}
WIDE = {
    'full': (640, 270), 'safe': (412, 214), 'top': 50,
    'places': {
        'caves': (-166, 96), 'lodge': (-96, 101), 'granary': (-38, 100), 'tower': (12, 98), 'guildhall': (72, 101), 'wood': (164, 98),
        'meadow': (-150, 192), 'stall_berry': (-76, 164), 'stall_timber': (-28, 164), 'stall_crystal': (20, 164), 'cabin': (78, 166),
        'harbour': (160, 198),
    },
    'ship': (222, 204),
    'river': ((116, 46), (120, 66), (113, 88), (118, 112), (112, 140), (118, 164), (120, 184), (140, 206)),
    'sea': lambda x, y: ((x - 262) / 170) ** 2 + ((y - 244) / 66) ** 2 < 1,
    'nodes': (
        (-166, 108), (-126, 112), (-94, 113), (-38, 113), (12, 112), (50, 113), (74, 114), (100, 114), (134, 115), (166, 112), (-122, 150),
        (-120, 178), (-76, 177), (-28, 178), (20, 178), (50, 178), (78, 179), (50, 146), (-52, 194), (0, 196),
    ),
    'links': (
        (0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7), (7, 8), (8, 9), (1, 10), (10, 11), (11, 12), (12, 13), (13, 14), (14, 15), (15, 16),
        (5, 17), (17, 15), (12, 18), (14, 19), (18, 19),
    ),
    'bridges': ((117, 115),),
    'lamps': ((-130, 104), (-64, 104), (40, 104), (102, 106), (-104, 168), (46, 168), (106, 170), (-52, 168), (-4, 168), (-190, 160)),
}


def chance(x, y, salt=0):
    return math.modf(abs(math.sin(x * 12.9898 + y * 78.233 + salt * 37.719) * 43758.5453))[0]


def noise(x, y, size, salt=0):
    x, y = x / size, y / size
    left, top = math.floor(x), math.floor(y)
    u, v = x - left, y - top
    u, v = u * u * (3 - 2 * u), v * v * (3 - 2 * v)
    a, b, c, d = (chance(left + dx, top + dy, salt) for dy in (0, 1) for dx in (0, 1))
    return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v


def away(x, y, points, flat=1.0):
    """How far it is to a line through these points."""
    best = 1e9
    for (ax, ay), (bx, by) in points:
        dx, dy = bx - ax, (by - ay) * flat
        px, py = x - ax, (y - ay) * flat
        along = max(0, min(1, (px * dx + py * dy) / (dx * dx + dy * dy or 1)))
        best = min(best, math.hypot(px - dx * along, py - dy * along))
    return best


def curve(points, steps=6):
    """The same line, but round."""
    found = []
    ends = [points[0], *points, points[-1]]
    for a, b, c, d in zip(ends, ends[1:], ends[2:], ends[3:]):
        for step in range(steps):
            t = step / steps
            found.append(tuple(.5 * (2 * b[i] + (c[i] - a[i]) * t + (2 * a[i] - 5 * b[i] + 4 * c[i] - d[i]) * t * t + (3 * b[i] - a[i] - 3 * c[i] + d[i]) * t ** 3) for i in (0, 1)))
    found.append(points[-1])
    return list(zip(found, found[1:]))


def scenery(plan):
    """The ground with paths, water, trees and shadows. Also where the water can glitter."""
    wide, high = plan['full']
    half = wide // 2
    rows = blank(wide, high)
    river, sparks = curve(plan['river']), []
    streets = [(plan['nodes'][a], plan['nodes'][b]) for a, b in plan['links']]
    streets += [((x, y), min(plan['nodes'], key=lambda n: math.hypot(n[0] - x, (n[1] - y) * 1.5 + (n[1] < y) * 99))) for name, (x, y) in plan['places'].items()
                if name not in ('harbour', 'meadow')]
    if plan is TALL:
        streets += [((-8, 220), (-24, 238)), ((76, 205), (66, 216))]
    else:
        streets += [((-120, 178), (-150, 196)), ((78, 179), (100, 190))]
    kinds = {}
    for py in range(high):
        for px in range(wide):
            x, y = px - half + .5, py + .5
            top = plan['top'] + math.sin(x * .031 + 1) * 3 + math.sin(x * .083) * 1.4
            if y < top:
                continue
            wobble = (noise(x, y, 7, 3) - .5) * 5
            to_river = away(x, y, river) - (3.5 + (y - plan['top']) * .022) + wobble * .35
            sea = plan['sea'](x + wobble, y + wobble * .6)
            wet = sea or to_river < 0
            if wet:
                kinds[px, py] = 'water'
            elif to_river < 2 or plan['sea'](x + wobble + 2, y + 3 + wobble * .6) and y > 200 - (plan is WIDE) * 30:
                kinds[px, py] = 'bank'
            elif away(x, y, streets, 1.5) < 5.2 + wobble * .7:
                kinds[px, py] = 'path'
            else:
                kinds[px, py] = 'grass'
    shade = {}
    for px, py in kinds:
        x, y = px - half, py
        dither = (BAYER[py % 4 * 4 + px % 4] + .5) / 16 - .5
        kind = kinds[px, py]
        if kind == 'water':
            above = next((step for step in range(1, 5) if kinds.get((px, py - step)) not in ('water', None)), 0)
            tone = 1 + (noise(x, y * 2.4, 13, 5) + dither * .5 > .62)
            colour = RAMPS['water'][0 if above == 1 else 1 if above in (2, 3) else tone]
            if above == 0 and noise(x, y * 3, 6, 8) > .8 and py % 3 == 0:
                colour = RAMPS['water'][3]
                if chance(px, py) > .75:
                    sparks.append((x, y))
        elif kind == 'bank':
            colour = PATH[2 + (chance(px, py) > .7)] if kinds.get((px, py + 1)) != 'water' else PATH[0]
        elif kind == 'path':
            v = noise(x, y, 5, 6) + dither * .5
            colour = PATH[2 if v > .32 else 1]
            if chance(px, py, 2) > .972:
                colour = PATH[3]
            if kinds.get((px, py - 1)) == 'grass':
                colour = PATH[0]
            elif kinds.get((px, py + 1)) == 'grass':
                colour = PATH[3]
        else:
            v = (noise(x, y * 1.6, 30, 1) * .65 + noise(x, y * 1.6, 11, 2) * .35) * 3.4 + dither * .9 + min(1, (y - plan['top']) / 60) - .7
            colour = GRASS[max(0, min(3, int(v)))]
            if kinds.get((px, py - 1)) is None:
                colour = GRASS[4]
            elif chance(px // 3, py // 2, 4) > .93 and (px + py) % 2 == 0:
                colour = GRASS[4] if chance(px // 3, py // 2, 5) > .4 else GRASS[0]
            elif kinds.get((px, py - 1)) == 'path':
                colour = GRASS[0]
        rows[py][px] = colour
        shade[px, py] = colour

    def dim(cx, cy, rx, ry, strength=95):
        for px in range(int(cx - rx), int(cx + rx) + 1):
            for py in range(int(cy - ry), int(cy + ry) + 1):
                if ((px + .5 - cx) / rx) ** 2 + ((py + .5 - cy) / ry) ** 2 <= 1 and 0 <= px < wide and 0 <= py < high and rows[py][px][3]:
                    put(rows, px, py, rgba('0c1030', strength))

    drawn = {name: draw() for name, draw in BUILDINGS.items() if name in plan['places']}
    for name, (x, y) in plan['places'].items():
        if name != 'harbour':
            dim(x + half + 3, y - 1, drawn[name].width * .5, 4.5)

    # Trees and flowers, wherever nothing else is. The nearest are drawn last.
    taken = [(x, y - drawn[name].height * .4, drawn[name].width * .5 + 6, drawn[name].height * .55 + 4) for name, (x, y) in plan['places'].items()]
    trees = []
    safe = plan['safe'][0] / 2
    for step in range(5200):
        x, y = (chance(step, 1, 9) - .5) * wide, plan['top'] + 6 + chance(step, 2, 9) * (high - plan['top'] + 20)
        outside = abs(x) > safe + 6 or y > plan['safe'][1] + 12
        if len(trees) > 400 or not outside and step > 900:
            continue
        cell = int(x + half), int(min(y, high - 1))
        if kinds.get(cell) != 'grass' or any(kinds.get((cell[0] + dx, cell[1] + dy)) in ('path', 'water') for dx in (-8, 0, 8) for dy in (4, 0, -5, -12, -20, -28)):
            continue
        if any(abs(x - cx) < rx + 7 and abs(y - 12 - cy) < ry + 8 for cx, cy, rx, ry in taken):
            continue
        if any(abs(x - tx) < (10 if outside else 20) and abs(y - ty) < (7 if outside else 16) for tx, ty, _kind in trees):
            continue
        if outside and noise(x, y, 34, 21) < .36:
            continue
        trees.append((x, y, 'pine' if noise(x, y, 40, 11) > .5 else 'round'))
    stamps = {'pine': tree('pine'), 'round': tree('round')}
    for stamp in stamps.values():
        stamp.outline('143a3a')
    flowers = 0
    for step in range(4000):
        px, py = int(chance(step, 3, 9) * wide), int(plan['top'] + 6 + chance(step, 4, 9) * (high - plan['top'] - 10))
        if flowers < wide // 4 and all(kinds.get((px + dx, py + dy)) == 'grass' for dx in (-2, 0, 2) for dy in (-2, 0, 2)) and noise(px, py, 26, 12) > .5:
            petal = ('ff8fb8', 'ffe27a', 'e8e4ff', '9fd8ff')[step % 4]
            for dx, dy in ((0, -1), (-1, 0), (1, 0), (0, 1)):
                put(rows, px + dx, py + dy, rgba(petal))
            put(rows, px, py, rgba('ffb03a' if step % 4 != 1 else 'fff8d6'))
            put(rows, px, py + 2, GRASS[0])
            flowers += 1
    for x, y, kind in sorted(trees, key=lambda one: one[1]):
        dim(x + half + 2, y - 1, 10, 3.4)
        paste(rows, stamps[kind].rows, int(x + half - 15), int(y - 34))
    # The land further out lies in the shade, so that the town stands out.
    for py in range(high):
        for px in range(wide):
            if rows[py][px][3]:
                out = max(0, (abs(px - half) - safe) / 46, (py - plan['safe'][1] - 4) / 34) + (BAYER[py % 4 * 4 + px % 4] / 16 - .5) * .22
                put(rows, px, py, rgba('0f1f3c', max(0, min(3, int(out * 4))) * 30))
    crossing = bridge().rows
    for x, y in plan['bridges']:
        paste(rows, crossing, x + half - 13, y - 7)
    return rows, sorted(sparks)[::max(1, len(sparks) // 60)]


def far():
    """Two ranges of hills in greys, which the game colours by the hour."""
    rows = blank(640, 64)
    for px in range(640):
        x = px - 320
        back = 14 + math.sin(x * .021 + 2) * 9 + math.sin(x * .057) * 4 + noise(x, 0, 5) * 3
        front = 34 + math.sin(x * .03) * 7 + math.sin(x * .011 + 1) * 5 + noise(x, 9, 4) * 2
        for y in range(64):
            if y >= front:
                rows[y][px] = (255, 255, 255, 255) if y > front + 1 or chance(px, 3) < .5 else (225, 225, 235, 255)
            elif y >= back:
                lit = noise(x, y, 9, 4) > .55 and y < back + 7
                rows[y][px] = (178, 178, 200, 255) if not lit else (196, 196, 216, 255)
    return rows


def gd(value):
    return 'Vector2(%s, %s)' % value


def spots():
    lines = ['class_name MapSpots', 'extends RefCounted', '## Where everything stands on the map, in cells from the middle at the top. Made by tools/draw_map.py: change it there.', '']
    for name, plan in (('TALL', TALL), ('WIDE', WIDE)):
        _rows, sparks = plan['drawn']
        lines += [
            f'const {name} := {{', f'\t"full": {gd(plan["full"])}, "safe": {gd(plan["safe"])}, "top": {plan["top"]}.0, "ship": {gd(plan["ship"])},',
            '\t"places": {', *(f'\t\t"{key}": {gd(at)},' for key, at in plan['places'].items()), '\t},',
            f'\t"nodes": [{", ".join(gd(at) for at in plan["nodes"])}],',
            f'\t"links": [{", ".join("Vector2i(%d, %d)" % link for link in plan["links"])}],',
            f'\t"lamps": [{", ".join(gd(at) for at in plan["lamps"])}],', f'\t"sparks": [{", ".join(gd(at) for at in sparks)}],', '}', '',
        ]
    return '\n'.join(lines).rstrip() + '\n'


def preview(plan, drawn):
    wide, high = plan['full']
    page = blank(wide, high, rgba('2b2f66'))
    paste(page, [row[320 - wide // 2:320 + wide // 2] for row in drawn['far']], 0, plan['top'] - 40)
    paste(page, plan['drawn'][0], 0, 0)
    things = [(name, at) for name, at in plan['places'].items()] + [('lamp', at) for at in plan['lamps']] + [('ship', plan['ship'])]
    for name, (x, y) in sorted(things, key=lambda one: one[1][1]):
        paste(page, drawn[name], x + wide // 2 - len(drawn[name][0]) // 2, y - len(drawn[name]))
    return page


if __name__ == '__main__':
    FOLDER.mkdir(parents=True, exist_ok=True)
    SPOTS.parent.mkdir(parents=True, exist_ok=True)
    drawn = {'far': far()}
    for name, draw in BUILDINGS.items():
        sheet = draw()
        drawn[name] = sheet.rows
        if any(colour[3] for row in sheet.lamps for colour in row):
            drawn[name + '_lit'] = sheet.lamps
    for name, plan in (('tall', TALL), ('wide', WIDE)):
        plan['drawn'] = scenery(plan)
        drawn[name] = plan['drawn'][0]
    for name, rows in drawn.items():
        (FOLDER / f'{name}.png').write_bytes(write(rows))
    SPOTS.write_text(spots())
    print(f'{len(drawn)} pictures drawn in {FOLDER}')
    if len(sys.argv) > 1:
        from pathlib import Path
        for name, plan, scale in (('tall', TALL, 3), ('wide', WIDE, 2)):
            Path(sys.argv[1].replace('.png', f'_{name}.png')).write_bytes(write(preview(plan, drawn), scale))
