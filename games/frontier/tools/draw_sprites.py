"""Draws the pictures of Quib Frontier into art/sprites. Run it with the Python of the site, from anywhere:

    python games/frontier/tools/draw_sprites.py [sheet.png]

The brush and the colours are those of scripts/draw_lucky_sprites.py: light from the top left, and an edge in a darker
shade of the thing's own colour. The quibs and the coin came from there too and are not touched. With a file name it also
saves everything on one sheet, for looking at it. The same script always gives the same files.
"""
import math
import sys
from pathlib import Path

GAME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GAME.parent.parent / 'scripts'))

from draw_lucky_sprites import RAMPS, Sheet as Brush  # noqa: E402
from Lucky.pixels import blank, mix, paste, put, read, rgba, write  # noqa: E402

FOLDER = GAME / 'art' / 'sprites'
INK = '1a1230'

# Edge, shade, middle, light, glint.
RAMPS.update({name: [rgba(colour) for colour in colours.split()] for name, colours in {
    'berry': '7a1240 c01f5c f0487f ff8cb0 ffe3ec',
    'wood': '4f2b22 7f4a2d b3753f dda55f f8d79a',
    'bark': '38211f 5b3828 7f5238 a47650 cda376',
    'stone': '3d3862 625f90 8f8eba bbbcdc ecedfb',
    'slate': '25245c 3b3f91 5f67c9 8f9bf0 cfd8ff',
    'crystal': '35289a 6450dc 9484ff c6bdff ffffff',
    'plaster': '8a6a5a cfa988 f0d3ab fff0d0 ffffff',
    'water': '1a4688 2874bc 48a8e4 8cdcff e8fbff',
    'white': '7f7aa8 beb9dc e6e3f7 fbfaff ffffff',
    'cloud': '2f2d5e 4d4c86 7472b0 a3a3d6 d9dbf6',
    'thatch': '7a4a18 b97a24 e5ad42 f9d478 fff3c0',
}.items()})


class Sheet(Brush):
    """Remembers what shines in the dark, which the map draws once more at night."""

    def __init__(self, width=32, height=32):
        super().__init__(width, height)
        self.lamps = blank(width, height)

    def shine(self, cells, colour):
        self.fill(cells, colour)
        for x, y in cells:
            put(self.lamps, x, y, rgba(colour))

    def line(self, x0, y0, x1, y1, colour, wide=1):
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        cells = set()
        for step in range(int(steps) + 1):
            x, y = round(x0 + (x1 - x0) * step / steps), round(y0 + (y1 - y0) * step / steps)
            cells |= {(x + dx, y + dy) for dx in range(wide) for dy in range(wide)}
        self.fill(cells, colour)
        return cells

    def planks(self, left, top, right, bottom, ramp='wood', gap=3, upright=False):
        """A wall of boards."""
        edge, shade, base, lit, glint = RAMPS[ramp]
        for x in range(left, right + 1):
            for y in range(top, bottom + 1):
                across, along = (x - left, y) if upright else (y - top, x)
                tone = base
                if across % gap == gap - 1:
                    tone = shade
                elif across % gap == 0:
                    tone = lit if x < (left + right) / 2 else base
                if (along * 7 + across // gap * 5) % 11 == 0 and across % gap != gap - 1:
                    tone = shade
                self.fill([(x, y)], tone)
        self.fill([(right, y) for y in range(top, bottom + 1)], edge)
        self.fill([(left, y) for y in range(top, bottom + 1)], edge)

    def blocks(self, left, top, right, bottom, ramp='stone', wide=6, high=4):
        """A wall of stones."""
        edge, shade, base, lit, glint = RAMPS[ramp]
        for x in range(left, right + 1):
            for y in range(top, bottom + 1):
                row = (y - top) // high
                u, v = (x - left + row % 2 * wide // 2) % wide, (y - top) % high
                tone = shade if u == wide - 1 or v == high - 1 else lit if u == 0 or v == 0 else base
                if x > left + (right - left) * .72:
                    tone = shade if tone == base else base if tone == lit else edge if (u == wide - 1 or v == high - 1) else tone
                self.fill([(x, y)], tone)
        self.fill([(x, y) for x in (left, right) for y in range(top, bottom + 1)], edge)

    def tiles(self, cells, ramp, high=3, wide=4):
        """A roof."""
        edge, shade, base, lit, glint = RAMPS[ramp]
        left, right = min(x for x, _ in cells), max(x for x, _ in cells)
        top = min(y for _, y in cells)
        for x, y in cells:
            row = (y - top) // high
            u, v = (x + row % 2 * wide // 2) % wide, (y - top) % high
            tone = shade if v == high - 1 else edge if u == wide - 1 and v == high - 2 else lit if v == 0 and x < (left + right) / 2 else base
            self.fill([(x, y)], tone)
        rim = {(x, y) for x, y in cells if any(near not in cells for near in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))}
        self.fill(rim, edge)
        self.fill({(x, y) for x, y in cells if (x, y) not in rim and (x, y - 1) in rim and (x, y - 2) not in cells}, glint)

    def window(self, x, y, wide=4, high=4, frame='4f2b22', cross=True):
        self.fill(self.box(x - 1, y - 1, x + wide, y + high), frame)
        self.shine(self.box(x, y, x + wide - 1, y + high - 1), 'ffc24a')
        self.shine(self.box(x, y, x + wide - 1, y + high // 2 - 1), 'ffe693')
        if cross:
            middle = {(x + wide // 2 - (wide % 2 == 0), row) for row in range(y, y + high)} if wide % 2 else set()
            self.fill(middle, frame)
            for cell in middle:
                self.lamps[cell[1]][cell[0]] = (0, 0, 0, 0)

    def door(self, x, y, wide, bottom, ramp='bark', knob=True):
        edge, shade, base, lit, _glint = RAMPS[ramp]
        cells = self.box(x, y, x + wide - 1, bottom)
        cells -= {(x, y), (x + wide - 1, y)}
        self.fill({(cx + dx, cy) for cx, cy in cells for dx in (-1, 0, 1)} | {(cx, cy - 1) for cx, cy in cells}, edge)
        for cx, cy in cells:
            self.fill([(cx, cy)], shade if (cx - x) % 3 == 2 else lit if cy == y + 1 else base)
        if knob:
            self.fill([(x + wide - 2, (y + bottom) // 2 + 1)], 'ffd36b')

    def outline(self, colour=INK):
        """A dark edge around everything, so that it stands off from the grass."""
        solid = {(x, y) for y, row in enumerate(self.rows) for x, at in enumerate(row) if at[3] > 200}
        self.fill({
            (x + dx, y + dy) for x, y in solid for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)) if (x + dx, y + dy) not in solid
        }, colour)

    def shadow(self, cx, cy, rx, ry=2.5):
        for x, y in self.oval(cx, cy, rx, ry):
            if not self.rows[y][x][3]:
                self.fill([(x, y)], rgba('0c0a22', 90))


def ring(sheet, cx, cy, outer, inner, ramp, steps=(-.45, .25, .72)):
    sheet.solid(sheet.oval(cx, cy, outer) - sheet.oval(cx, cy, inner), ramp, steps=steps)


def awning(sheet, left, right, top, drop, first, second='white', stripe=4):
    """A striped cloth with a scalloped lower edge."""
    for x in range(left, right + 1):
        ramp = RAMPS[(first, second)[(x - left) // stripe % 2]]
        u = (x - left) % stripe
        low = drop - (u in (0, stripe - 1))
        for y in range(top, low + 1):
            tone = 3 if y < top + 2 else 2 if y < drop - 3 else 1
            sheet.fill([(x, y)], ramp[tone])
        sheet.fill([(x, low + 1)], ramp[0])
        sheet.fill([(x, top - 1)], ramp[0])
    sheet.fill([(x, y) for x in (left - 1, right + 1) for y in range(top, drop)], RAMPS[first][0])


def dot(sheet, x, y, ramp):
    """A small round thing, 4 wide, such as a berry on a counter."""
    edge, shade, base, lit, glint = RAMPS[ramp]
    sheet.stamp(x, y, ('.ee.', 'elbe', 'ebse', '.ee.'), {'e': edge, 'l': glint, 'b': base, 's': shade})


# ---------- Goods ----------

def berry():
    sheet = Sheet()
    for cx, cy, r in ((21.5, 13, 6.6), (9.5, 15, 7), (17, 22.5, 7.6)):
        sheet.solid(sheet.oval(cx, cy, r), 'berry', steps=(-.6, .1, .68))
        sheet.fill([(int(cx - r / 2) + dx, int(cy - r / 2) + dy) for dx, dy in ((0, 0), (1, 0), (0, 1))], 'ffffff')
        sheet.fill([(int(cx + r / 2.2), int(cy + r / 2.4))], RAMPS['berry'][3])
    sheet.solid(sheet.polygon((15, 9), (17, 3), (27, 1), (25, 7), (19, 10)), 'green', steps=(-.4, .2, .8))
    sheet.solid(sheet.polygon((16, 10), (13, 4), (4, 4), (7, 9), (12, 11)), 'green', steps=(-.4, .2, .8))
    sheet.line(18, 8, 23, 4, RAMPS['green'][1])
    sheet.line(12, 8, 8, 6, RAMPS['green'][1])
    sheet.fill([(15, 8), (15, 9), (16, 9), (16, 10), (15, 10)], RAMPS['green'][0])
    return sheet


def _log(sheet, cx, cy, r, back=9):
    """A log that comes towards you, from the right."""
    edge, shade, base, lit, glint = RAMPS['bark']
    body = sheet.oval(cx + back, cy - back * .3, r) | sheet.oval(cx, cy, r)
    for step in range(back * 2):
        body |= sheet.oval(cx + step / 2, cy - step * .15, r)
    sheet.solid(body, 'bark', steps=(-.35, .2, .6))
    for offset in (-3, 1):
        sheet.line(cx + 4, cy + offset - 1, cx + back + 2, cy + offset - 4, shade)
    sheet.fill(sheet.oval(cx, cy, r), RAMPS['wood'][0])
    sheet.fill(sheet.oval(cx, cy, r - .9), RAMPS['wood'][3])
    sheet.fill(sheet.oval(cx, cy, r - 2) - sheet.oval(cx, cy, r - 2.9), RAMPS['wood'][2])
    sheet.fill(sheet.oval(cx - .5, cy - .5, 1.2), RAMPS['wood'][1])
    sheet.fill([(int(cx - r / 2), int(cy - r / 2 - .5)), (int(cx - r / 2) - 1, int(cy - r / 2 + .5))], RAMPS['wood'][4])


def timber():
    sheet = Sheet()
    _log(sheet, 18.5, 21.5, 5.9, 7)
    _log(sheet, 7.5, 23, 5.9, 7)
    _log(sheet, 12, 13, 5.9, 9)
    leaf = sheet.polygon((22, 7), (24, 2), (30, 1), (29, 6), (25, 9))
    sheet.solid(leaf, 'green', steps=(-.4, .2, .8))
    sheet.line(24, 7, 27, 4, RAMPS['green'][0])
    return sheet


def _shard(sheet, x, top, bottom, half, lean=0, ramp='crystal'):
    """One crystal: a prism with a lit, a middle and a dark side."""
    edge, shade, base, lit, glint = RAMPS[ramp]
    tip, neck = (x + lean, top), top + half * 1.5
    whole = sheet.polygon(tip, (x + half + lean * .8, neck), (x + half, bottom), (x - half, bottom), (x - half + lean * .8, neck))
    sheet.solid(whole, ramp)
    sheet.fill(sheet.polygon(tip, (x - half * .15 + lean * .8, neck), (x - half * .15, bottom), (x - half, bottom), (x - half + lean * .8, neck)) & whole, lit)
    sheet.fill(sheet.polygon(tip, (x + half * .4 + lean * .8, neck), (x - half * .15 + lean * .8, neck)) & whole, glint)
    sheet.fill(sheet.polygon((x + half * .4 + lean * .8, neck), (x + half + lean * .8, neck), (x + half, bottom), (x + half * .4, bottom)) & whole, shade)
    rim = {cell for cell in whole if any(near not in whole for near in (
        (cell[0] - 1, cell[1]), (cell[0] + 1, cell[1]), (cell[0], cell[1] - 1), (cell[0], cell[1] + 1)))}
    sheet.fill(rim, edge)


def crystal():
    sheet = Sheet()
    sheet.glow(16, 17, 15.5, '9484ff', 120)
    _shard(sheet, 25, 11, 27, 3.8, 3, 'water')
    _shard(sheet, 7, 12, 27, 3.8, -3, 'crystal')
    _shard(sheet, 16, 2, 28, 5.6, 0)
    sheet.solid(sheet.polygon((3, 28), (6, 24.5), (12, 25.5), (17, 24), (23, 25.5), (27, 24.5), (30, 28), (27, 30.5), (6, 30.5)), 'stone', steps=(-.2, .4, .9))
    sheet.twinkle(27, 6, arms='c6bdff')
    return sheet


# ---------- What the cabin can get ----------

def cabin():
    sheet = Sheet()
    sheet.fill(sheet.box(22, 3, 25, 12), RAMPS['stone'][1])
    sheet.fill(sheet.box(22, 3, 22, 12) | sheet.box(21, 3, 26, 4), RAMPS['stone'][3])
    sheet.planks(5, 15, 26, 28)
    roof = sheet.polygon((16, 2), (31, 16), (31, 19), (27, 19), (16, 9), (5, 19), (1, 19), (1, 16))
    sheet.fill(sheet.polygon((16, 8), (26, 17), (26, 19), (6, 19), (6, 17)), RAMPS['wood'][1])
    sheet.solid(roof, 'red', steps=(-.5, -.1, .4))
    sheet.window(8, 20, 5, 5)
    sheet.door(18, 19, 6, 28)
    sheet.shine([(15, 13), (16, 13), (15, 14), (16, 14)], 'ffe693')
    sheet.fill(sheet.box(4, 29, 27, 29), RAMPS['stone'][1])
    return sheet


def cart():
    sheet = Sheet()
    for x, y in ((8, 8), (12, 6), (16, 8), (20, 6), (10, 10), (14, 9), (18, 9), (22, 9)):
        dot(sheet, x, y, 'berry')
    sheet.solid(sheet.polygon((3, 12), (28, 12), (25, 22), (7, 22)), 'wood', steps=(-.5, .1, .7))
    sheet.line(5, 15, 26, 15, RAMPS['wood'][1])
    sheet.line(6, 18, 25, 18, RAMPS['wood'][1])
    sheet.line(26, 14, 31, 8, RAMPS['bark'][1], 2)
    for x in (10, 21):
        sheet.line(x, 13, x, 21, RAMPS['wood'][0])
    ring(sheet, 14, 23.5, 7.2, 4.8, 'bark', (-.6, .1, .6))
    for turn in range(4):
        dx, dy = round(math.cos(math.pi * turn / 4) * 4.4), round(math.sin(math.pi * turn / 4) * 4.4)
        sheet.line(13.5 - dx, 23 - dy, 13.5 + dx, 23 + dy, RAMPS['bark'][3])
    sheet.solid(sheet.oval(14, 23.5, 2.2), 'gold')
    return sheet


def shutters():
    sheet = Sheet()
    sheet.fill(sheet.box(9, 5, 22, 25), RAMPS['wood'][0])
    sheet.shine(sheet.box(11, 7, 20, 23), 'ffc24a')
    sheet.shine(sheet.box(11, 7, 20, 13), 'ffe693')
    sheet.fill(sheet.box(15, 7, 16, 23) | sheet.box(11, 14, 20, 15), RAMPS['wood'][0])
    for left, right in ((1, 9), (22, 30)):
        sheet.solid(sheet.box(left, 4, right, 26), 'teal', steps=(-.9, -.2, .7))
        for y in range(7, 25, 3):
            sheet.fill(sheet.box(left + 2, y, right - 2, y), RAMPS['teal'][0])
            sheet.fill(sheet.box(left + 2, y + 1, right - 2, y + 1), RAMPS['teal'][3])
    sheet.solid(sheet.box(6, 26, 25, 29), 'wood', steps=(-.8, .1, .6))
    for x, ramp in ((8, 'berry'), (13, 'gold'), (18, 'berry')):
        dot(sheet, x, 23, ramp)
    return sheet


def tools():
    """A pick and an axe, crossed."""
    sheet = Sheet()
    sheet.solid(sheet.polygon((8, 8), (11, 5.5), (30, 28), (26.5, 31)), 'wood', steps=(-.3, .1, .5))
    sheet.solid(sheet.polygon((20.5, 4), (24, 6.5), (5.5, 31), (2, 28)), 'wood', steps=(-.3, .1, .5))
    sheet.solid(sheet.polygon((20, 3), (12, .5), (5, 4), (1, 11), (2.5, 20), (6, 12.5), (9, 9), (13, 6)), 'stone', steps=(-.45, .05, .55))
    sheet.solid(sheet.polygon((21, 9.5), (25, 4), (31.5, 5), (31, 13), (26, 19), (23.5, 13)), 'slate', steps=(-.45, .05, .55))
    return sheet


# ---------- Places ----------

def _stall(good, ramp):
    sheet = Sheet()
    edge, shade, base, lit, _glint = RAMPS['wood']
    sheet.fill(sheet.box(6, 13, 25, 20), '2b1c3f')
    sheet.fill(sheet.box(4, 11, 5, 29) | sheet.box(26, 11, 27, 29), shade)
    sheet.fill(sheet.box(4, 11, 4, 29) | sheet.box(26, 11, 26, 29), base)
    awning(sheet, 2, 29, 4, 12, ramp)
    sheet.planks(3, 21, 28, 29, upright=True, gap=4)
    sheet.fill(sheet.box(2, 20, 29, 21), lit)
    sheet.fill(sheet.box(2, 22, 29, 22), edge)
    if good == 'berry':
        for x, y in ((7, 17), (11, 17), (15, 17), (19, 17), (9, 15), (13, 15), (17, 15)):
            dot(sheet, x, y, 'berry')
    elif good == 'timber':
        for x, y in ((9.5, 17.5), (15.5, 17.5), (21.5, 17.5), (12.5, 13.6), (18.5, 13.6)):
            sheet.fill(sheet.oval(x, y, 2.9), edge)
            sheet.fill(sheet.oval(x, y, 2.1), lit)
            sheet.fill(sheet.oval(x, y, 1), base)
    else:
        for x, top, half in ((9, 14, 2), (14, 13, 2.4), (19, 15, 2), (23, 14, 1.8)):
            sheet.solid(sheet.polygon((x, top - 1), (x + half + .6, top + 2.4), (x + half + .6, 20), (x - half - .6, 20), (x - half - .6, top + 2.4)), 'crystal', steps=(-1, -.3, .5), edge=False)
    sheet.fill(sheet.box(4, 30, 27, 30), INK)
    return sheet


def lodge():
    sheet = Sheet()
    sheet.fill(sheet.box(4, 12, 27, 28), RAMPS['plaster'][2])
    sheet.fill(sheet.box(20, 12, 27, 28), RAMPS['plaster'][1])
    for x in (4, 10, 20, 26):
        sheet.fill(sheet.box(x, 14, x + 1, 28), RAMPS['bark'][1])
    sheet.tiles(sheet.polygon((8, 3), (24, 3), (31, 14.5), (31, 16), (1, 16), (1, 14.5)), 'violet')
    sheet.solid(sheet.polygon((16, 4), (23, 13), (23, 17), (9, 17), (9, 13)), 'plaster', steps=(-.6, 0, .6))
    sheet.solid(sheet.polygon((16, 1), (26, 14), (22, 14), (16, 6), (10, 14), (6, 14)), 'violet', steps=(-.4, .1, .6))
    sheet.solid(sheet.oval(16, 12, 3.4), 'gold', steps=(-.4, .2, .7))
    sheet.window(6, 20, 3, 4)
    sheet.window(23, 20, 3, 4)
    sheet.door(13, 20, 6, 28)
    sheet.fill(sheet.box(2, 29, 29, 30), RAMPS['stone'][1])
    sheet.fill(sheet.box(2, 29, 29, 29), RAMPS['stone'][3])
    return sheet


def granary():
    sheet = Sheet()
    sheet.planks(7, 12, 24, 28, upright=True, gap=3)
    for y in (16, 24):
        sheet.fill(sheet.box(7, y, 24, y), RAMPS['bark'][0])
        sheet.fill(sheet.box(8, y - 1, 23, y - 1), RAMPS['wood'][4])
    sheet.solid(sheet.polygon((16, 0), (20, 3), (29, 13), (28, 15), (4, 15), (3, 13), (12, 3)), 'thatch', steps=(-.5, 0, .5))
    for x0, x1 in ((13, 7), (16, 15), (18, 24)):
        sheet.line(x0, 4, x1, 13, RAMPS['thatch'][1])
    sheet.shine(sheet.box(13, 18, 18, 22), 'ffc24a')
    sheet.shine(sheet.box(13, 18, 18, 19), 'ffe693')
    sheet.fill(sheet.box(12, 17, 19, 17) | sheet.box(12, 23, 19, 23) | sheet.box(12, 17, 12, 23) | sheet.box(19, 17, 19, 23), RAMPS['bark'][0])
    # Full to the top: coins at the foot.
    for x, y in ((3, 25), (7, 26), (22, 26), (26, 25), (24, 23)):
        dot(sheet, x, y, 'gold')
    sheet.fill(sheet.box(5, 30, 27, 30), INK)
    return sheet


def tower():
    sheet = Sheet()
    sheet.blocks(10, 13, 21, 29)
    sheet.fill(sheet.box(8, 11, 23, 13), RAMPS['wood'][1])
    sheet.fill(sheet.box(8, 11, 23, 11), RAMPS['wood'][3])
    sheet.shine(sheet.box(11, 6, 20, 10), 'ffc24a')
    sheet.shine(sheet.oval(16, 8, 2.6), 'fff8d6')
    sheet.fill(sheet.box(10, 5, 10, 11) | sheet.box(21, 5, 21, 11), RAMPS['bark'][1])
    sheet.solid(sheet.polygon((16, -1), (24, 5), (24, 7), (8, 7), (8, 5)), 'slate', steps=(-.4, .1, .6))
    sheet.window(15, 17, 3, 4, '3d3862', cross=False)
    sheet.door(14, 24, 5, 29)
    sheet.fill(sheet.box(8, 30, 23, 30), RAMPS['stone'][0])
    return sheet


def _boat(sheet, sail='white', mark='berry'):
    sheet.fill(sheet.box(15, 2, 16, 23), RAMPS['bark'][2])
    sheet.solid(sheet.polygon((18, 4), (28, 18), (18, 20)), sail, steps=(-.6, -.1, .6))
    sheet.solid(sheet.polygon((14, 6), (14, 20), (4, 19)), sail, steps=(-.6, -.1, .6))
    sheet.solid(sheet.oval(21, 15, 2.2), mark)
    sheet.solid(sheet.polygon((15, 1), (15, 5), (9, 3)), mark, steps=(-.4, .1, .6))
    sheet.solid(sheet.polygon((1, 20), (31, 20), (26, 28), (7, 28)), 'wood', steps=(-.45, .1, .6))
    sheet.line(4, 23, 28, 23, RAMPS['wood'][0])
    sheet.fill([(10, 25), (15, 25), (20, 25)], 'ffe693')


def _waves(sheet, top, left=0, right=31):
    edge, shade, base, lit, glint = RAMPS['water']
    for x in range(left, right + 1):
        up = (x // 2) % 4 in (1, 2)
        for y in range(top - up, sheet.height - 1):
            if (x in (left, right)) and y > sheet.height - 3:
                continue
            sheet.fill([(x, y)], glint if y == top - up else lit if y == top - up + 1 else base if y < top + 3 else shade)


def ship():
    sheet = Sheet()
    _boat(sheet)
    _waves(sheet, 27)
    return sheet


def harbour():
    sheet = Sheet()
    # A lighthouse at the end of a pier.
    sheet.glow(9, 7, 9, 'ffe27a', 130)
    for y in range(10, 24):
        half = 3 + (y - 10) // 5
        ramp = RAMPS['berry' if (y - 10) // 4 % 2 else 'white']
        for x in range(9 - half, 9 + half):
            sheet.fill([(x, y)], ramp[0] if x in (9 - half, 8 + half) else ramp[1] if x > 9 else ramp[3])
    sheet.fill(sheet.box(4, 9, 13, 10), RAMPS['slate'][1])
    sheet.shine(sheet.box(6, 5, 11, 8), 'ffe693')
    sheet.shine(sheet.box(8, 6, 9, 7), 'ffffff')
    sheet.solid(sheet.polygon((9, 0), (14, 4.6), (4, 4.6)), 'slate')
    sheet.fill(sheet.box(1, 23, 30, 25), RAMPS['wood'][2])
    sheet.fill(sheet.box(1, 23, 30, 23), RAMPS['wood'][4])
    sheet.fill(sheet.box(1, 26, 30, 26), RAMPS['wood'][0])
    for x in (3, 13, 22, 28):
        sheet.fill(sheet.box(x, 26, x + 1, 30), RAMPS['bark'][1])
    sheet.solid(sheet.box(17, 16, 23, 22), 'wood', steps=(-.6, .1, .7))
    sheet.line(18, 17, 22, 21, RAMPS['wood'][0])
    sheet.solid(sheet.box(24, 18, 28, 22), 'teal', steps=(-.6, .1, .7))
    _waves(sheet, 28)
    return sheet


def guildhall():
    sheet = Sheet()
    sheet.blocks(4, 14, 27, 28)
    for left in (1, 24):
        sheet.blocks(left, 9, left + 6, 28, wide=4)
        sheet.fill([(left + dx, 8) for dx in (0, 1, 3, 5, 6)] + [(left + dx, 7) for dx in (0, 1, 3, 5, 6)], RAMPS['stone'][2])
        sheet.window(left + 2, 13, 3, 4, '3d3862', cross=False)
    sheet.tiles(sheet.polygon((16, 4), (25, 14), (25, 16), (7, 16), (7, 14)), 'teal')
    sheet.fill(sheet.box(15, 0, 15, 6), RAMPS['bark'][2])
    sheet.solid(sheet.polygon((16, 0), (23, 1), (21, 2.5), (23, 4.6), (16, 4.6)), 'gold')
    sheet.door(12, 20, 8, 28)
    for left in (9, 21):
        sheet.fill(sheet.box(left, 18, left + 1, 24), 'f0487f')
        sheet.fill([(left, 25)], 'c01f5c')
    sheet.fill(sheet.box(1, 29, 30, 30), RAMPS['stone'][0])
    return sheet


# ---------- Things ----------

def _cloth(ramp='berry', mark='gold'):
    sheet = Sheet()
    sheet.solid(sheet.box(4, 3, 27, 5, 1), 'wood', steps=(-.7, 0, .5))
    sheet.solid(sheet.oval(4, 4.5, 2.2), 'gold')
    sheet.solid(sheet.oval(28, 4.5, 2.2), 'gold')
    sheet.solid(sheet.polygon((7, 6), (25, 6), (25, 29), (16, 23.5), (7, 29)), ramp, steps=(-.6, .15, .85))
    if mark:
        points = []
        for corner in range(10):
            reach, angle = (5.6, 2.6)[corner % 2], -math.pi / 2 + math.tau * corner / 10
            points.append((16 + math.cos(angle) * reach, 14.5 + math.sin(angle) * reach))
        sheet.solid(sheet.polygon(*points), mark, steps=(-.6, 0, .5))
    return sheet


def banner():
    return _cloth()


def shield():
    sheet = Sheet()
    whole = sheet.polygon((16, 1), (28, 5), (28, 16), (24, 24), (16, 31), (8, 24), (4, 16), (4, 5))
    sheet.solid(whole, 'gold', steps=(-.6, .1, .7))
    inner = sheet.polygon((16, 4), (25, 7), (25, 16), (22, 22.5), (16, 27.5), (10, 22.5), (7, 16), (7, 7))
    sheet.solid(inner, 'blue', steps=(-.5, .15, .7))
    sheet.fill({(x, y) for x, y in inner if x >= 16}, RAMPS['blue'][1])
    sheet.fill({(x, y) for x, y in inner if x in (15, 16)} | {(x, y) for x, y in inner if y in (13, 14)}, RAMPS['blue'][4])
    return sheet


def spyglass():
    sheet = Sheet()

    def tube(a, b, half, ramp):
        (ax, ay), (bx, by) = a, b
        far = math.hypot(bx - ax, by - ay)
        nx, ny = -(by - ay) / far * half, (bx - ax) / far * half
        sheet.solid(sheet.polygon((ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)), ramp, steps=(-.3, .1, .45))
    tube((3, 28), (11, 20.5), 2.6, 'wood')
    tube((9.5, 22), (18, 14), 3.8, 'gold')
    tube((16.5, 15.5), (26.5, 6), 5.2, 'wood')
    tube((24, 8.4), (28, 4.6), 6, 'gold')
    sheet.fill(sheet.polygon((24.3, 1.6), (26, .4), (31.4, 6.2), (30, 8)), '8cdcff')
    sheet.fill([(26, 2), (27, 3)], 'ffffff')
    return sheet


def _cloud(sheet, ramp='cloud', up=0):
    cells = sheet.oval(10, 13 - up, 6.6) | sheet.oval(18, 10 - up, 8) | sheet.oval(25, 14 - up, 5.6) | sheet.box(5, 13 - up, 28, 19 - up, 2)
    sheet.solid(cells, ramp, steps=(-.4, .1, .62))


def storm():
    sheet = Sheet()
    for x, y in ((6, 21), (10, 25), (23, 21), (27, 24), (4, 27), (22, 27)):
        sheet.line(x, y, x - 1, y + 3, '8cdcff')
    _cloud(sheet)
    sheet.solid(sheet.polygon((17, 15), (22, 15), (18.5, 21), (22, 21), (12.5, 32), (15.5, 23.5), (11.5, 23.5)), 'gold', steps=(-.6, -.1, .5))
    return sheet


def bloom():
    """Plenty: a flower wide open."""
    sheet = Sheet()
    sheet.line(16, 18, 15, 31, RAMPS['green'][1], 2)
    sheet.solid(sheet.polygon((16, 28), (20, 22), (28, 21), (26, 27), (20, 30)), 'green')
    sheet.solid(sheet.polygon((15, 29), (11, 23), (4, 23), (6, 28), (11, 31)), 'green')
    for turn in range(6):
        angle = math.tau * turn / 6 + math.pi / 6
        sheet.solid(sheet.oval(16 + math.cos(angle) * 6.6, 12 + math.sin(angle) * 6.6, 4.9), 'pink', steps=(-.6, 0, .6))
    sheet.solid(sheet.oval(16, 12, 4.4), 'gold', steps=(-.4, .1, .6))
    return sheet


def shortage():
    """Little to find: a bare, drooping twig in dry earth."""
    sheet = Sheet()
    sheet.solid(sheet.oval(16, 27, 13, 4), 'bark', steps=(-.4, .4, .8))
    for x0, y0, x1, y1 in ((7, 27, 11, 28), (17, 29, 22, 27), (13, 26, 15, 25), (22, 25, 25, 26)):
        sheet.line(x0, y0, x1, y1, RAMPS['bark'][0])
    twig = RAMPS['wood'][2]
    sheet.line(15, 26, 15, 13, twig, 2)
    sheet.line(15, 14, 20, 7, twig, 2)
    sheet.line(20, 7, 25, 8, twig, 2)
    sheet.line(15, 18, 9, 13, twig, 2)
    sheet.line(9, 13, 6, 15, twig)
    sheet.solid(sheet.polygon((25, 9), (28, 11), (28, 17), (25, 20), (23, 15)), 'thatch', steps=(-.4, .2, .8))
    sheet.solid(sheet.polygon((5, 15), (8, 17), (7, 22), (4, 23), (3, 18)), 'thatch', steps=(-.4, .2, .8))
    sheet.fill([(20, 23), (21, 23), (21, 22), (22, 23)], RAMPS['thatch'][1])
    return sheet


def sun():
    sheet = Sheet()
    sheet.glow(16, 16, 16, 'ffc53d', 120)
    for turn in range(8):
        angle = math.tau * turn / 8
        far = 15.4 if turn % 2 == 0 else 13.8
        side = angle + math.pi / 2
        sheet.solid(sheet.polygon(
            (16 + math.cos(angle) * far, 16 + math.sin(angle) * far),
            (16 + math.cos(angle) * 9 + math.cos(side) * 2.6, 16 + math.sin(angle) * 9 + math.sin(side) * 2.6),
            (16 + math.cos(angle) * 9 - math.cos(side) * 2.6, 16 + math.sin(angle) * 9 - math.sin(side) * 2.6)), 'amber', edge=False)
    sheet.solid(sheet.oval(16, 16, 7.8), 'gold', steps=(-.5, .1, .65))
    return sheet


def scroll():
    sheet = Sheet()
    sheet.solid(sheet.box(7, 5, 24, 26), 'plaster', steps=(-.7, -.1, .5))
    for y, right in ((10, 21), (13, 19), (16, 21), (19, 17)):
        sheet.fill(sheet.box(10, y, right, y), RAMPS['bark'][2])
    for y in (2, 24):
        sheet.solid(sheet.box(4, y, 27, y + 5, 1), 'thatch', steps=(-.5, .2, .8))
        sheet.fill(sheet.box(3, y + 1, 4, y + 4) | sheet.box(27, y + 1, 28, y + 4), RAMPS['bark'][1])
    sheet.solid(sheet.oval(21.5, 21, 3), 'red')
    return sheet


def chest():
    sheet = Sheet()
    sheet.glow(16, 13, 15, 'ffc53d', 110)
    sheet.solid(sheet.polygon((4, 12), (6, 4), (26, 4), (28, 12)), 'wood', steps=(-.5, 0, .6))
    sheet.fill(sheet.box(4, 11, 27, 16), '3a1c1c')
    for x, y in ((6, 12), (10, 10), (14, 11), (18, 10), (22, 12), (12, 13), (17, 13)):
        dot(sheet, x, y, 'gold')
    sheet.solid(sheet.box(3, 16, 28, 29), 'wood', steps=(-.6, 0, .7))
    sheet.line(5, 22, 26, 22, RAMPS['wood'][1])
    for x in (6, 24):
        sheet.fill(sheet.box(x, 16, x + 1, 29), RAMPS['gold'][1])
        sheet.fill(sheet.box(x, 16, x, 28), RAMPS['gold'][3])
        sheet.fill(sheet.box(x, 5, x + 1, 10), RAMPS['gold'][1])
    sheet.solid(sheet.box(13, 16, 18, 22, 1), 'gold')
    sheet.fill([(15, 18), (16, 18), (15, 19), (16, 19), (15, 20)], '4f2b22')
    return sheet


def lock():
    sheet = Sheet()
    arch = (sheet.oval(16, 11, 8.6) | sheet.box(8, 11, 23, 17)) - sheet.oval(16, 11, 5) - sheet.box(11, 11, 20, 17)
    sheet.solid(arch, 'stone', steps=(-.4, .1, .6))
    sheet.solid(sheet.box(4, 14, 27, 29, 2), 'gold', steps=(-.6, .1, .75))
    sheet.fill(sheet.oval(16, 20, 2.6) | sheet.box(15, 21, 16, 25), '5a2c10')
    return sheet


def bell():
    sheet = Sheet()
    ring(sheet, 16, 4, 3.2, 1.4, 'gold')
    sheet.solid(sheet.oval(16, 27.5, 3.4), 'amber')
    body = sheet.oval(16, 13, 8.2, 8.5) | sheet.polygon((7.8, 13), (24.2, 13), (25, 20), (29, 25.6), (3, 25.6), (7, 20))
    sheet.solid(body, 'gold', steps=(-.5, .1, .65))
    sheet.line(6, 21, 25, 21, RAMPS['gold'][1])
    sheet.fill(sheet.box(11, 9, 12, 16), RAMPS['gold'][4])
    return sheet


def anchor():
    sheet = Sheet()
    cells = (sheet.oval(16, 5.5, 4.4) - sheet.oval(16, 5.5, 1.9)) | sheet.box(14, 9, 17, 27) | sheet.box(8, 11, 23, 14, 1)
    cells |= (sheet.oval(16, 17.5, 13, 12.5) - sheet.oval(16, 14.5, 10.4, 11.3)) & sheet.box(0, 19, 31, 31)
    cells |= sheet.polygon((3, 15), (9, 21), (1, 23)) | sheet.polygon((29, 15), (31, 23), (23, 21))
    sheet.solid(cells, 'blue', steps=(-.5, .05, .55))
    return sheet


def map_():
    sheet = Sheet()
    for left, right, tilt in ((2, 11, 2), (11, 20, -2), (20, 29, 2)):
        panel = sheet.polygon((left, 6 - tilt / 2), (right + 1, 6 + tilt / 2), (right + 1, 27 + tilt / 2), (left, 27 - tilt / 2))
        sheet.solid(panel, 'plaster', steps=(-9, -.4, .8) if tilt > 0 else (-.2, 9, 9), edge=False)
    whole = {(x, y) for y in range(32) for x in range(32) if sheet.rows[y][x][3]}
    sheet.fill({c for c in whole if any(n not in whole for n in ((c[0] - 1, c[1]), (c[0] + 1, c[1]), (c[0], c[1] - 1), (c[0], c[1] + 1)))}, RAMPS['plaster'][0])
    sheet.fill((sheet.oval(8, 12, 4, 3) | sheet.oval(23, 21, 4.6, 3)) & whole, '6fd6b8')
    for x, y in ((7, 23), (9, 21), (11, 20), (14, 19), (16, 17), (18, 15), (20, 13)):
        sheet.fill([(x, y), (x + 1, y)], 'c22a45')
    for step in range(5):
        sheet.fill([(21 + step, 8 + step), (22 + step, 8 + step), (25 - step, 8 + step), (26 - step, 8 + step)], 'c22a45')
    return sheet


def hammer():
    sheet = Sheet()
    sheet.solid(sheet.polygon((3, 27), (18, 11), (22, 15), (7, 31)), 'wood', steps=(-.3, .1, .5))
    sheet.solid(sheet.polygon((10, 9), (18, 1), (29, 12), (27, 19), (22, 17), (17, 12), (14, 13)), 'stone', steps=(-.45, .05, .55))
    return sheet


def lunch():
    """A bundle on a cloth: bread, berries and cheese."""
    sheet = Sheet()
    sheet.solid(sheet.oval(12, 12, 9, 6.6), 'thatch', steps=(-.5, .1, .6))
    for x in (7, 11, 15):
        sheet.line(x, 8, x + 2, 11, RAMPS['thatch'][4])
    sheet.solid(sheet.polygon((17, 15), (27, 8), (30, 16), (30, 19), (17, 19)), 'gold', steps=(-.2, .5, .9))
    sheet.fill([(22, 16), (23, 16), (26, 14), (27, 17)], RAMPS['gold'][1])
    sheet.solid(sheet.polygon((1, 17), (31, 17), (27, 29), (5, 29)), 'red', steps=(-.6, .1, .7))
    for x in range(2, 30):
        for y in range(18, 28):
            if (x // 3 + y // 3) % 2 == 0 and sheet.rows[y][x][:3] not in (RAMPS['red'][0][:3],):
                put(sheet.rows, x, y, rgba('fff3e0', 190))
    dot(sheet, 14, 14, 'berry')
    dot(sheet, 10, 15, 'berry')
    return sheet


def key():
    sheet = Sheet()
    cells = (sheet.oval(10, 10, 8.6) - sheet.oval(10, 10, 4.2)) | sheet.polygon((14, 18), (18, 14), (31, 27), (27, 31))
    cells |= sheet.polygon((24, 21), (28, 17), (31, 20), (27, 24)) | sheet.polygon((19, 16), (22, 13), (25, 16), (22, 19))
    sheet.solid(cells, 'gold', steps=(-.45, .1, .6))
    return sheet


def flag():
    """Whitish, so that the game can give it any colour."""
    sheet = Sheet()
    wave = {(x, y) for x in range(7, 30) for y in range(3, 20) if 3 <= y - round(math.sin((x - 7) / 3.6) * 1.6) <= 17 and not (x > 24 and abs(y - 10.5) < (x - 24) * .9)}
    for x, y in wave:
        tone = (3, 4, 2, 1)[int((x - 7) / 3.6 / math.pi * 2 + .5) % 4]
        rim = any(near not in wave for near in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))
        sheet.fill([(x, y)], ['8f8bb0', 'c9c6de', 'e2e0f0', 'f3f2fb', 'ffffff'][0 if rim else tone])
    sheet.fill(sheet.box(5, 1, 6, 30), '9d99bd')
    sheet.fill(sheet.box(5, 1, 5, 30), 'e2e0f0')
    sheet.fill(sheet.box(4, 0, 7, 1), 'ffffff')
    return sheet


# ---------- Guild crests: twelve shields that differ in colour, cut and sign ----------

SIGNS = {
    'moon': lambda s: s.oval(15.5, 15, 6.5) - s.oval(19, 13, 5.6),
    'sun': lambda s: s.oval(16, 15, 3.6) | {(x, y) for x, y in s.oval(16, 15, 7.4) if (abs(x + .5 - 16) < 1 or abs(y + .5 - 15) < 1 or abs(abs(x + .5 - 16) - abs(y + .5 - 15)) < 1) and math.hypot(x + .5 - 16, y + .5 - 15) > 4.6},
    'leaf': lambda s: s.polygon((21, 7), (22, 14), (18, 20), (12, 21), (10, 16), (13, 10)) - {(12 + n, 19 - n) for n in range(8)},
    'gem': lambda s: s.polygon((12, 9), (20, 9), (23.4, 13), (16, 23), (8.6, 13)) - s.box(10, 13, 21, 13),
    'paw': lambda s: s.oval(16, 18.4, 4.4, 3.6) | s.oval(10.5, 14, 1.9, 2.4) | s.oval(14, 10.6, 1.9, 2.5) | s.oval(18, 10.6, 1.9, 2.5) | s.oval(21.5, 14, 1.9, 2.4),
    'wave': lambda s: {(x, y) for x in range(9, 23) for y in range(9, 22) if (y - round(math.sin(x / 2.2) * 1.5)) % 5 in (0, 1) and 9 < y < 21},
    'crown': lambda s: s.polygon((8.5, 10), (12.5, 14), (16, 8), (19.5, 14), (23.5, 10), (22, 21), (10, 21)),
    'star': lambda s: s.polygon(*[(16 + math.cos(-math.pi / 2 + math.tau * n / 10) * (7.8, 3.4)[n % 2], 15.4 + math.sin(-math.pi / 2 + math.tau * n / 10) * (7.8, 3.4)[n % 2]) for n in range(10)]),
    'bolt': lambda s: s.polygon((17, 7), (21, 7), (18, 13), (22, 13), (13, 24), (15, 16), (11, 16)),
    'tree': lambda s: s.polygon((16, 6), (22, 14), (19.5, 14), (23, 20), (9, 20), (12.5, 14), (10, 14)) | s.box(15, 20, 16, 23),
    'anchor': lambda s: (s.oval(16, 9, 2.4) - s.oval(16, 9, 1)) | s.box(15, 11, 16, 22) | s.box(12, 13, 19, 14) | ((s.oval(16, 16, 7, 7) - s.oval(16, 15, 5.2, 5.6)) & s.box(0, 17, 31, 31)),
    'flame': lambda s: s.polygon((17, 5), (21, 12), (22, 17), (20, 22), (12, 22), (10, 17), (12, 12), (14, 14)) - s.polygon((16, 15), (18, 19), (17, 22), (15, 22), (14, 19)),
}
CUTS = (
    ((4, 4), (16, 1.6), (28, 4), (28, 17), (23, 25), (16, 30.6), (9, 25), (4, 17)),
    ((4, 3), (28, 3), (28, 20), (16, 30.6), (4, 20)),
    ((16, 1), (29, 8), (29, 22), (16, 31), (3, 22), (3, 8)),
)
CRESTS = (
    ('moon', 'slate', 'gold'), ('sun', 'red', 'gold'), ('leaf', 'green', 'white'), ('gem', 'violet', 'white'), ('paw', 'amber', 'white'),
    ('wave', 'blue', 'white'), ('crown', 'plum', 'gold'), ('star', 'teal', 'white'), ('bolt', 'stone', 'gold'), ('tree', 'thatch', 'green'),
    ('anchor', 'water', 'gold'), ('flame', 'night', 'amber'),
)


def crest(number):
    sign, field, figure = CRESTS[number]
    sheet = Sheet()
    whole = sheet.polygon(*CUTS[number % 3])
    sheet.solid(whole, 'iron' if figure == 'gold' else 'gold', steps=(-.6, .1, .7))
    inner = {c for c in whole if all((c[0] + dx, c[1] + dy) in whole for dx in (-2, 0, 2) for dy in (-2, 0, 2))}
    sheet.solid(inner, field, steps=(-.7, .1, .9))
    cells = SIGNS[sign](sheet)
    sheet.fill({(x + 1, y + 1) for x, y in cells}, RAMPS[field][0])
    ramp = RAMPS[figure]
    for x, y in cells:
        sheet.fill([(x, y)], ramp[3] if (x, y - 1) not in cells or (x - 1, y) not in cells else ramp[2])
    return sheet


# ---------- Runes ----------

# A stone for each rarity, and a sign for what it helps with.
STONES = ('stone', 'green', 'blue', 'violet', 'gold')
SHINE = ('ecedfb', 'a0ec84', 'a8e0ff', 'c3a6ff', 'ffe27a')
MARKS = {
    'harvest': ('....#....', '.#..#..#.', '.##.#.##.', '..#####..', '.#..#..#.', '.##.#.##.', '..#####..', '....#....', '....#....'),
    'haste': ('.....##..', '....##...', '...##....', '..######.', '.######..', '....##...', '...##....', '..##.....', '..#......'),
    'shelter': ('....#....', '...###...', '..##.##..', '.##...##.', '##.....##', '#.#####.#', '..#...#..', '..#...#..', '..#...#..'),
    'guard': ('#########', '#...#...#', '#...#...#', '#########', '#...#...#', '##..#..##', '.##.#.##.', '..#####..', '....#....'),
    'voyage': ('....#....', '....##...', '....###..', '....####.', '....#....', '#########', '.#######.', '..#####..', '.........'),
    'trade': ('....#....', '..#####..', '.#..#....', '.#..#....', '..#####..', '....#..#.', '....#..#.', '..#####..', '....#....'),
    'craft': ('.#######.', '#########', '#########', '.#######.', '....#....', '....#....', '....#....', '....#....', '...###...'),
}


def rune(kind, level):
    sheet, ramp = Sheet(), STONES[level]
    edge, shade, base, lit, glint = RAMPS[ramp]
    if level:
        sheet.glow(16, 16.5, 12 + level, SHINE[level], 50 + 25 * level)
    body = sheet.polygon((10, 3), (21, 2), (27, 9), (26, 24), (20, 30), (9, 29), (5, 22), (6, 9))
    sheet.solid(body, ramp, steps=(-.7, .05, .7))
    sheet.line(8, 12, 9, 24, lit)
    sheet.line(24, 12, 23, 24, shade)
    rows = MARKS[kind]
    cells = {(12 + x, 12 + y) for y, row in enumerate(rows) for x, at in enumerate(row) if at == '#'}
    sheet.fill({(x + 1, y + 1) for x, y in cells} - cells, glint if level == 4 else edge)
    sheet.fill(cells, edge if level == 4 else 'ffffff')
    sheet.fill([(11, 6), (12, 6), (11, 7), (20, 5)], glint)
    if level >= 3:
        sheet.twinkle(27, 5, arms=SHINE[level])
    if level == 4:
        sheet.twinkle(5, 27, arms=SHINE[level])
    return sheet


def evr():
    """A coin that nobody takes for that of the town: blue, with an E."""
    sheet = Sheet()
    sheet.solid(sheet.oval(16, 16, 13.5), 'water', steps=(-.6, .1, .7))
    sheet.fill(sheet.oval(16, 16, 10.6) - sheet.oval(16, 16, 9.6), RAMPS['water'][1])
    letter = sheet.box(11, 9, 14, 22) | sheet.box(11, 9, 21, 11) | sheet.box(11, 14, 19, 16) | sheet.box(11, 20, 21, 22)
    sheet.fill({(x + 1, y + 1) for x, y in letter} - letter, RAMPS['water'][0])
    sheet.fill(letter, 'ffffff')
    return sheet


def workshop():
    """An anvil with a rune on it."""
    sheet = Sheet()
    sheet.glow(16, 10, 10, 'c3a6ff', 120)
    sheet.solid(sheet.polygon((11, 2), (20, 1), (22, 6), (20, 13), (12, 13), (10, 7)), 'violet', steps=(-.6, .1, .7))
    sheet.fill({(16, y) for y in range(4, 11)} | {(14, 5), (15, 6), (17, 6), (18, 5), (14, 8), (15, 9), (17, 9), (18, 8)}, 'ffffff')
    sheet.solid(sheet.polygon((1, 15), (30, 15), (30, 18), (22, 21), (20, 25), (12, 25), (10, 21), (4, 19)), 'iron', steps=(-.5, .1, .7))
    sheet.solid(sheet.box(8, 25, 24, 30), 'iron', steps=(-.8, 0, .6))
    sheet.twinkle(26, 8, arms='ffe27a')
    return sheet


THINGS = {
    'berry': berry, 'timber': timber, 'crystal': crystal, 'cabin': cabin, 'cart': cart, 'shutters': shutters, 'tools': tools,
    'stall_berry': lambda: _stall('berry', 'berry'), 'stall_timber': lambda: _stall('timber', 'green'),
    'stall_crystal': lambda: _stall('crystal', 'violet'),
    'lodge': lodge, 'granary': granary, 'tower': tower, 'harbour': harbour, 'ship': ship, 'guildhall': guildhall, 'banner': banner,
    'shield': shield, 'spyglass': spyglass, 'storm': storm, 'bloom': bloom, 'shortage': shortage, 'sun': sun, 'scroll': scroll,
    'chest': chest, 'lock': lock, 'bell': bell, 'anchor': anchor, 'map': map_, 'hammer': hammer, 'lunch': lunch, 'key': key, 'flag': flag,
    'evr': evr, 'workshop': workshop,
    **{f'rune_{kind}_{level}': (lambda kind=kind, level=level: rune(kind, level)) for kind in MARKS for level in range(len(STONES))},
    **{f'crest_{number}': (lambda number=number: crest(number)) for number in range(12)},
}


# What pages of the site show too, enlarged.
ON_PAGES = ('coin', 'berry', 'timber', 'crystal', 'evr', 'lock', 'chest', 'ship', 'storm', 'solquib', 'workshop')
PAGES = GAME.parent.parent / 'Tome' / 'static' / 'images' / 'frontier'


def contact(pictures, across, scale, path, colour='241b3f', cell=36):
    """Everything on one sheet, enlarged."""
    down = -(-len(pictures) // across)
    page = blank(across * cell, down * cell, rgba(colour))
    for number, rows in enumerate(pictures):
        left = number % across * cell + (cell - len(rows[0])) // 2
        paste(page, rows, left, number // across * cell + (cell - len(rows)) // 2)
    Path(path).write_bytes(write(page, scale))


if __name__ == '__main__':
    drawn = {name: draw().rows for name, draw in THINGS.items()}
    for name, rows in drawn.items():
        (FOLDER / f'{name}.png').write_bytes(write(rows))
    PAGES.mkdir(parents=True, exist_ok=True)
    for name in ON_PAGES:
        (PAGES / f'{name}.png').write_bytes(write(read((FOLDER / f'{name}.png').read_bytes()), 4))
    for name in drawn:
        if name.startswith('rune_'):
            # For the picture of its asset, and for pages.
            (PAGES / f'{name}.png').write_bytes(write(drawn[name], 4))
    print(f'{len(drawn)} pictures drawn in {FOLDER}')
    if len(sys.argv) > 1:
        old = [read(path.read_bytes()) for path in sorted(FOLDER.glob('*.png')) if path.stem not in drawn]
        contact([*drawn.values(), *old], 8, 4, sys.argv[1])
