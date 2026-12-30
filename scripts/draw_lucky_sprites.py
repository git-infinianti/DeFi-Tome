"""Draws the pictures of the casino into Tome/static/lucky/sprites/. Run it with the Python of the site:

    python scripts/draw_lucky_sprites.py

The quibs come from Quibloom, just as the game draws them. Everything else is drawn here, with the same light from the
top left and an edge in a darker shade of its own colour. The same script always gives the same files.
"""
import math
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / 'Tome'
sys.path.insert(0, str(SITE))

from Lucky.pixels import blank, mix, paste, put, read, rgba, write  # noqa: E402
from Quibloom import art  # noqa: E402

FOLDER = SITE / 'static' / 'lucky' / 'sprites'
SIZE = 32
KIND_OF = {form: kind for kind, forms in art.kinds().items() for form in forms}
QUIBS = (
    'solquib', 'lunquib', 'dusquib', 'bloomquib', 'mossquib', 'bramquib', 'peonquib', 'violquib', 'thornquib', 'coralquib',
    'tidequib', 'murkquib',
)
DRESSED = {
    'king': ('solquib', {'hat': 'crown', 'hat_colour': 'wine', 'back': 'cape'}),
    'queen': ('peonquib', {'hat': 'tiara'}),
    'knight': ('lunquib', {'coat': 'silver', 'hat': 'knight', 'held': 'woodsword'}),
    'joker': ('tidequib', {'hat': 'jester'}),
    'wizard': ('mossquib', {'coat': 'midnight', 'hat': 'wizard', 'held': 'wand'}),
    'pirate': ('coralquib', {'hat': 'pirate', 'face': 'eyepatch'}),
}

# Edge, shade, middle, light, glint.
RAMPS = {name: [rgba(colour) for colour in colours.split()] for name, colours in {
    'gold': '9c4f16 e08a1e ffc53d ffe27a fff8d6',
    'amber': 'a8480f f07c1c ffa634 ffd061 fff3c0',
    'cream': 'b9762a f2b84b ffe08a fff2bd ffffff',
    'red': '7d1734 c22a45 ee4a58 ff8379 ffd9cc',
    'pink': '8c2a5e d3568f ff8fb8 ffbdd4 fff0f5',
    'violet': '4a2c86 6f49c4 9a74ee c3a6ff f1e8ff',
    'blue': '27509c 3b83dc 66b8fa a8e0ff f2fcff',
    'teal': '136a72 22a3a0 6fe0d0 b0f6e6 f2fffb',
    'green': '1c6440 2f9a55 5ccb69 a0ec84 eaffcf',
    'iron': '3a2f5c 57497f 7c6da8 a79bcd e6dffa',
    'plum': '3d1741 6d2a63 9d4080 cd6b9c f7c1d6',
    'night': '3a2e63 241b3f 2e2350 43356b 6a589c',
}.items()}


class Sheet:
    """A picture in the making. Shapes are sets of cells."""

    def __init__(self, width=SIZE, height=SIZE):
        self.width, self.height, self.rows = width, height, blank(width, height)

    def cells(self, inside):
        """The cells whose middle is inside."""
        return {(x, y) for y in range(self.height) for x in range(self.width) if inside(x + .5, y + .5)}

    def oval(self, cx, cy, rx, ry=None):
        ry = ry or rx
        return self.cells(lambda x, y: ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1)

    def box(self, left, top, right, bottom, cut=0):
        """A box, both ends counted, with cut corners."""
        return {
            (x, y) for x in range(left, right + 1) for y in range(top, bottom + 1)
            if min(x - left, right - x) + min(y - top, bottom - y) >= cut
        }

    def polygon(self, *points):
        def inside(x, y):
            found = False
            for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
                if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                    found = not found
            return found
        return self.cells(inside)

    def fill(self, cells, colour):
        colour = rgba(colour) if isinstance(colour, str) else colour
        for x, y in cells:
            put(self.rows, x, y, colour)

    def solid(self, cells, ramp, steps=(-.45, .25, .72), edge=True):
        """A shape with light from the top left. steps: where shade, middle and light end, from -1 to 1."""
        ramp = RAMPS[ramp] if isinstance(ramp, str) else ramp
        left, right = min(x for x, _ in cells), max(x for x, _ in cells)
        top, bottom = min(y for _, y in cells), max(y for _, y in cells)
        wide, high = max(1, right - left), max(1, bottom - top)
        for x, y in cells:
            u, v = 2 * (x - left) / wide - 1, 2 * (y - top) / high - 1
            lit = -(u * .55 + v * .83)
            tone = 1 + sum(lit > step for step in steps)
            is_edge = edge and any(near not in cells for near in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))
            put(self.rows, x, y, ramp[0 if is_edge else tone])

    def stamp(self, left, top, rows, colours):
        """Rows of letters, each with its colour. A dot is left out."""
        for dy, row in enumerate(rows):
            for dx, letter in enumerate(row):
                if letter in colours:
                    self.fill([(left + dx, top + dy)], colours[letter])

    def glow(self, cx, cy, radius, colour, strength=110):
        """Soft light behind a thing, in steps like everything else."""
        for x in range(self.width):
            for y in range(self.height):
                away = math.hypot(x + .5 - cx, y + .5 - cy) / radius
                if away < 1:
                    put(self.rows, x, y, rgba(colour, int(strength * (5 - int(away * 5)) ** 2 / 25)))

    def twinkle(self, x, y, colour='ffffff', arms='fff3c0'):
        self.fill([(x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)], arms)
        self.fill([(x, y)], colour)


def middle(rows):
    """The picture moved so that it lies in the middle."""
    used = [(x, y) for y, row in enumerate(rows) for x, colour in enumerate(row) if colour[3]]
    left, right = min(x for x, _ in used), max(x for x, _ in used)
    top, bottom = min(y for _, y in used), max(y for _, y in used)
    moved = blank(len(rows[0]), len(rows))
    paste(moved, rows, (len(rows[0]) - left - right) // 2, (len(rows) - top - bottom) // 2)
    return moved


def quib(form, **worn):
    traits = {'kind': KIND_OF[form], 'coat': 'natural', 'eyes': 'bright', **worn}
    return middle(read(art.picture(traits, form, scale=1, scene=False)))


# ---------- Things ----------

def egg():
    return middle(read(art.picture({'kind': 'minquib', 'coat': 'natural'}, 'egg', scale=1, scene=False)))


def light():
    sheet = Sheet()
    sheet.glow(16, 16.5, 15, '9ff5ff', 190)
    sheet.solid(sheet.oval(16, 16.5, 7.6), 'teal')
    sheet.fill(sheet.oval(15, 15.5, 4), 'e4fff9')
    sheet.fill(sheet.oval(14.5, 15, 2.2), 'ffffff')
    for x, y in ((5, 8), (26, 9), (24, 26)):
        sheet.twinkle(x, y, arms='9ff5ff')
    return sheet.rows


def _rays(sheet, cx, cy, count, inner, outer, half, turn=0.0):
    cells = set()
    for ray in range(count):
        angle = turn + math.tau * ray / count
        reach = outer[ray % len(outer)]
        side = angle + math.pi / 2
        cells |= sheet.polygon(
            (cx + math.cos(angle) * reach, cy + math.sin(angle) * reach),
            (cx + math.cos(angle) * inner + math.cos(side) * half, cy + math.sin(angle) * inner + math.sin(side) * half),
            (cx + math.cos(angle) * inner - math.cos(side) * half, cy + math.sin(angle) * inner - math.sin(side) * half),
        )
    return cells


def golden_light():
    sheet = Sheet()
    sheet.glow(16, 16, 16, 'ffb03a', 190)
    sheet.solid(_rays(sheet, 16, 16, 8, 5, (15.6, 12.4), 4.2) | sheet.oval(16, 16, 9), 'amber', edge=True)
    sheet.solid(sheet.oval(16, 16, 7.4), 'gold', edge=False)
    sheet.fill(sheet.oval(16, 16, 5.2), 'ffe88f')
    sheet.fill(sheet.oval(15.5, 15.5, 3.6), 'fffbe6')
    sheet.fill(sheet.oval(15, 15, 2), 'ffffff')
    return sheet.rows


def _drop(sheet):
    return sheet.oval(16, 19.5, 9.6) | sheet.polygon((17, 1.5), (18.6, 5), (24.4, 14.5), (25.6, 19.5), (6.4, 19.5), (7.6, 14.5), (14, 6.5))


def sun_drop():
    sheet = Sheet()
    sheet.solid(_drop(sheet), 'amber')
    face = RAMPS['red'][1]
    sheet.fill(_rays(sheet, 16, 20, 8, 3, (7.4, 6.6), 1.9), 'ffe27a')
    sheet.fill(sheet.oval(16, 20, 4.2), 'fff8d6')
    sheet.fill([(14, 19), (17, 19)], face)
    sheet.fill([(15, 21), (16, 21)], face)
    sheet.fill([(13, 9), (12, 10), (11, 12)], 'ffffff')
    return sheet.rows


def moon_drop():
    sheet = Sheet()
    sheet.solid(_drop(sheet), 'blue')
    moon = sheet.oval(15.5, 20, 5.8) - sheet.oval(18.8, 18.4, 4.9)
    sheet.fill(moon, 'fffbe6')
    sheet.twinkle(20, 18, arms='d9f3ff')
    sheet.fill([(13, 9), (12, 10), (11, 12)], 'ffffff')
    return sheet.rows


def lantern():
    sheet = Sheet()
    sheet.glow(16, 17, 16, 'ff9a3c', 190)
    iron = RAMPS['iron']
    sheet.fill((sheet.oval(16, 4.5, 4) - sheet.oval(16, 4.5, 2.6)), iron[3])
    body = sheet.box(7, 9, 24, 25, 3)
    sheet.solid(body, 'red')
    for x in range(8, 24):
        if x in (11, 20):
            sheet.fill([(x, y) for y in range(10, 25)], RAMPS['red'][1])
    sheet.fill(sheet.oval(16, 17.5, 4.9, 6), 'ffa634')
    sheet.fill(sheet.oval(16, 18, 3.6, 4.6), 'ffe27a')
    sheet.fill(sheet.oval(16, 19, 2, 2.8), 'ffffff')
    for top in (7, 25):
        sheet.solid(sheet.box(9, top, 22, top + 2, 1), 'gold', steps=(-.9, -.1, .5))
    sheet.fill([(15, y) for y in range(28, 32)] + [(16, y) for y in range(28, 32)], 'ffc53d')
    sheet.fill([(14, 30), (17, 30), (14, 31), (17, 31)], 'e08a1e')
    return sheet.rows


def star():
    sheet = Sheet()
    points = []
    for corner in range(10):
        reach, angle = (15.6, 7.4)[corner % 2], -math.pi / 2 + math.tau * corner / 10
        points.append((16 + math.cos(angle) * reach, 17 + math.sin(angle) * reach))
    sheet.solid(sheet.polygon(*points), 'cream', steps=(-.35, .05, .5))
    eye = 'a05a1c'
    sheet.fill([(12, 15), (12, 16), (12, 17), (19, 15), (19, 16), (19, 17)], eye)
    sheet.fill([(14, 19), (15, 20), (16, 20), (17, 19)], eye)
    sheet.fill([(10, 18), (11, 18), (20, 18), (21, 18)], 'ff9fae')
    return sheet.rows


def seven():
    sheet = Sheet()
    figure = sheet.polygon((5, 4), (27, 4), (27, 9.6), (18.4, 28), (10.6, 28), (18.6, 11), (10, 11), (10, 13), (5, 13))
    wide = {(x + dx, y + dy) for x, y in figure for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    sheet.fill({(x + dx, y + dy) for x, y in wide for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))}, RAMPS['gold'][0])
    sheet.solid(wide, 'gold', edge=False)
    sheet.solid(figure, 'red', edge=False)
    sheet.fill([(x, 5) for x in range(7, 24)] + [(6, y) for y in range(5, 10)], 'ffd9cc')
    return sheet.rows


LETTERS_BAR = {
    'B': ('####.', '##.##', '##.##', '####.', '##.##', '##.##', '####.'),
    'A': ('.###.', '##.##', '##.##', '#####', '##.##', '##.##', '##.##'),
    'R': ('####.', '##.##', '##.##', '####.', '###..', '##.#.', '##.##'),
}


def bar():
    sheet = Sheet()
    sheet.solid(sheet.box(1, 7, 30, 24, 2), 'gold')
    sheet.solid(sheet.box(3, 9, 28, 22, 1), 'violet', steps=(-.6, .35, .8))
    for number, letter in enumerate('BAR'):
        sheet.stamp(5 + number * 8 - number, 13, LETTERS_BAR[letter], {'#': RAMPS['violet'][0]})
        sheet.stamp(5 + number * 8 - number, 12, LETTERS_BAR[letter], {'#': 'ffffff'})
    return sheet.rows


def clover():
    sheet = Sheet()
    sheet.solid(sheet.polygon((14.6, 16), (17.4, 16), (19.6, 24), (24, 29), (21, 31), (16.6, 25)), 'green', steps=(.2, .8, 2))
    # Four hearts with their tips together, a little turned.
    for turn in (-.18, math.pi / 2 - .18, math.pi - .18, -math.pi / 2 - .18):
        ahead, side = (math.cos(turn), math.sin(turn)), (-math.sin(turn), math.cos(turn))

        def at(far, wide):
            return 16 + ahead[0] * far + side[0] * wide, 14.5 + ahead[1] * far + side[1] * wide
        cells = sheet.oval(*at(9.4, 3.5), 3.9) | sheet.oval(*at(9.4, -3.5), 3.9)
        cells |= sheet.polygon(at(.4, 0), at(8.2, 7), at(10.6, 0), at(8.2, -7))
        sheet.solid(cells, 'green', steps=(-.5, .15, .8))
        sheet.fill({(int(x), int(y)) for x, y in (at(step, 0) for step in range(2, 8))}, RAMPS['green'][3])
    return sheet.rows


def gem():
    sheet = Sheet()
    edge, shade, base, lit, glint = RAMPS['teal']
    whole = sheet.polygon((8, 5), (24, 5), (31, 13), (16, 30), (1, 13))
    sheet.solid(whole, 'teal')
    for points, colour in (
        (((8, 6), (12, 6), (9.5, 13), (2.5, 13)), lit), (((12, 6), (20, 6), (22, 13), (10, 13)), glint),
        (((20, 6), (24, 6), (29.5, 13), (22.5, 13)), base),
        (((2.5, 13), (10, 13), (16, 28.6)), base), (((10, 13), (22, 13), (16, 28.6)), lit), (((22, 13), (29.5, 13), (16, 28.6)), shade),
    ):
        sheet.fill(sheet.polygon(*points) & whole, colour)
    sheet.fill([(x, 13) for x in range(3, 29)], base)
    sheet.fill({cell for cell in whole if any(near not in whole for near in (
        (cell[0] - 1, cell[1]), (cell[0] + 1, cell[1]), (cell[0], cell[1] - 1), (cell[0], cell[1] + 1)))}, edge)
    sheet.twinkle(6, 7, arms='ffffff')
    return sheet.rows


def crown():
    sheet = Sheet()
    sheet.solid(sheet.polygon((2, 8), (9, 15), (16, 4), (23, 15), (30, 8), (27, 25), (5, 25)), 'gold', steps=(-.5, .1, .6))
    sheet.solid(sheet.box(4, 23, 27, 28, 1), 'gold', steps=(-.8, .2, .7))
    for cx, cy, ramp in ((2.5, 7.5, 'red'), (16, 3.5, 'pink'), (29.5, 7.5, 'red')):
        sheet.solid(sheet.oval(cx, cy, 2.6), ramp, steps=(-.2, .3, .6))
    sheet.stamp(14, 16, ('.##.', '####', '####', '.##.'), {'#': 'ee4a58'})
    sheet.fill([(15, 16), (14, 17)], 'ffd9cc')
    for x in (8, 22):
        sheet.fill([(x, 19), (x + 1, 19), (x, 20), (x + 1, 20)], '66b8fa')
        sheet.fill([(x, 19)], 'f2fcff')
    sheet.fill([(x, 25) for x in range(6, 27, 3)], 'fff8d6')
    return sheet.rows


def coin():
    sheet = Sheet()
    sheet.solid(sheet.oval(16, 16, 13.6), 'gold', steps=(-.6, .2, .8))
    inner = sheet.oval(16, 16, 10.6)
    sheet.fill(inner - sheet.oval(16, 16, 9.6), 'e08a1e')
    lit = 'fff8d6'
    shape = sheet.oval(16, 17, 5.4, 6) | sheet.oval(16, 14.6, 4.2, 5.8)
    sheet.fill(shape, 'b0641a')
    sheet.fill({(x, y) for x, y in shape if (x + 1, y + 1) in shape and (x - 1, y - 1) in shape}, 'ffe27a')
    sheet.stamp(12, 15, ('.#..#..#', '#.##.##.', '........'), {'#': 'b0641a'})
    sheet.fill([(14, 12), (15, 11), (14, 13)], lit)
    sheet.fill([(6, 11), (7, 9), (8, 8), (10, 6), (9, 7), (5, 13)], lit)
    return sheet.rows


def leaf():
    sheet = Sheet()
    blade = sheet.polygon((29, 3), (17, 4), (8, 9), (4, 17), (6, 25), (14, 27), (22, 22), (27, 13))
    sheet.solid(blade, 'green', steps=(-.35, .2, .7))
    sheet.fill([(4 + step, 28 - step) for step in range(22)] + [(3, 29), (3, 28), (2, 30), (2, 29)], RAMPS['green'][0])
    for x, y, dx, dy in ((12, 19, 0, -1), (17, 14, 0, -1), (13, 20, 1, 0), (18, 15, 1, 0)):
        sheet.fill([(x + dx * step, y + dy * step) for step in range(1, 6)], RAMPS['green'][1] if dy else RAMPS['green'][0])
    return sheet.rows


def thorn():
    sheet = Sheet()
    sheet.solid(_rays(sheet, 16, 16, 10, 6, (15.8, 13.4), 3, math.pi / 10) | sheet.oval(16, 16, 9), 'plum')
    sheet.solid(sheet.oval(16, 16, 7.4), 'plum', edge=False)
    eye = 'ffe27a'
    sheet.stamp(11, 13, ('##....##', '.##..##.', '.##..##.'), {'#': eye})
    sheet.fill([(13, 19), (14, 18), (15, 18), (16, 18), (17, 18), (18, 19)], '2a0f30')
    return sheet.rows


def chip():
    sheet = Sheet()
    whole = sheet.oval(16, 16, 14)
    sheet.solid(whole, 'pink', steps=(-.6, .4, .9))
    for x, y in whole:
        away, turn = math.hypot(x + .5 - 16, y + .5 - 16), math.degrees(math.atan2(y + .5 - 16, x + .5 - 16)) % 60
        if 9.6 < away < 13 and not 15 < turn < 45:
            sheet.fill([(x, y)], 'fff0f5')
    sheet.fill(sheet.oval(16, 16, 9.4), RAMPS['pink'][0])
    sheet.solid(sheet.oval(16, 16, 8.4), 'pink', steps=(-.7, .3, .8), edge=False)
    sheet.stamp(11, 11, ('.##..##.', '########', '########', '########', '.######.', '..####..', '...##...'), {'#': 'ffffff'})
    return middle(sheet.rows)


GLYPHS = {
    'a': (
        '.....####.....', '.....####.....', '....######....', '....######....', '...###..###...', '...###..###...', '..####..####..',
        '..###....###..', '..##########..', '.############.', '.####....####.', '.###......###.', '#####....#####', '#####....#####',
    ),
    'k': (
        '#####...#####.', '#####...#####.', '.###....###...', '.###...###....', '.###..###.....', '.###.###......', '.#######......',
        '.########.....', '.####.####....', '.###...####...', '.###....####..', '.###.....###..', '#####...######', '#####...######',
    ),
    'q': (
        '....######....', '..##########..', '.####....####.', '.###......###.', '####......####', '###........###', '###........###',
        '###........###', '###...##...###', '####..###.####', '.###...######.', '.####...####..', '..###########.', '....#####.####',
    ),
    'j': (
        '.....########.', '.....########.', '........###...', '........###...', '........###...', '........###...', '........###...',
        '........###...', '##......###...', '###.....###...', '####....###...', '.####..####...', '..########....', '...######.....',
    ),
    '10': (
        '..##....####..', '.###...######.', '####..###..###', '####..##....##', '.###..##....##', '.###..##....##', '.###..##....##',
        '.###..##....##', '.###..##....##', '.###..##....##', '.###..##....##', '.###..###..###', '#####..######.', '#####...####..',
    ),
}


def card(letter, ramp):
    sheet = Sheet()
    sheet.solid(sheet.box(2, 1, 29, 30, 3), 'night', steps=(-.9, .1, .75))
    colours = RAMPS[ramp]
    sheet.fill(sheet.box(4, 3, 27, 28, 2) - sheet.box(5, 4, 26, 27, 2), mix(colours[0], RAMPS['night'][2], 35))
    figure = {
        (9 + dx, 9 + dy) for dy, row in enumerate(GLYPHS[letter]) for dx, one in enumerate(row) if one == '#'
    }
    sheet.fill({(x + dx, y + dy) for x, y in figure for dx in (-1, 0, 1) for dy in (-1, 0, 1, 2)}, colours[0])
    sheet.fill({(x, y + 1) for x, y in figure}, colours[1])
    for x, y in figure:
        sheet.fill([(x, y)], colours[4] if y < 13 else colours[3] if y < 18 else colours[2])
    return sheet.rows


def card_back():
    sheet = Sheet(32, 44)
    sheet.fill(sheet.box(0, 0, 31, 43, 2), 'fff2bd')
    sheet.fill(sheet.box(1, 1, 30, 42, 1), 'b9762a')
    sky = sheet.box(2, 2, 29, 41)
    for x, y in sky:
        sheet.fill([(x, y)], mix(rgba('17122b'), rgba('4a2c86'), (y - 2) * 2 // 10 * 10))
    sheet.fill(sheet.box(4, 4, 27, 39, 2) - sheet.box(5, 5, 26, 38, 2), '9a74ee')
    for x, y in ((8, 9), (23, 8), (24, 34), (7, 33)):
        sheet.twinkle(x, y, arms='ffd36b')
    for x, y in ((13, 7), (18, 10), (6, 17), (25, 20), (7, 24), (25, 27), (12, 36), (19, 35)):
        sheet.fill([(x, y)], 'c3a6ff')
    sheet.glow(16, 22, 12, 'ffd36b', 60)
    paste(sheet.rows, egg(), 0, 6)
    return sheet.rows


def floor():
    """Two tones of night, so close that text on top stays easy to read. Fits against itself on all sides."""
    sheet = Sheet()
    for x in range(SIZE):
        for y in range(SIZE):
            across, down = min(x, SIZE - x), min(y, SIZE - y)
            diamond = across + down
            colour = '17122b' if diamond < 16 else '1a1530'
            if diamond == 16:
                colour = '211a3c'
            sheet.fill([(x, y)], colour)
    for cx, cy in ((0, 0), (16, 16)):
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            sheet.fill([((cx + dx) % SIZE, (cy + dy) % SIZE)], '2b2249' if dx or dy else '3a2e60')
    return sheet.rows


THINGS = {
    'egg': egg, 'light': light, 'golden_light': golden_light, 'sun_drop': sun_drop, 'moon_drop': moon_drop, 'lantern': lantern,
    'star': star, 'seven': seven, 'bar': bar, 'clover': clover, 'gem': gem, 'crown': crown, 'coin': coin, 'leaf': leaf, 'thorn': thorn,
    'chip': chip, 'card_back': card_back, 'floor': floor,
}
CARDS = {'a': 'pink', 'k': 'gold', 'q': 'violet', 'j': 'teal', '10': 'green'}


def pictures():
    """(id, rows of pixels) of everything."""
    for form in QUIBS:
        yield form, quib(form)
    for name, (form, worn) in DRESSED.items():
        yield name, quib(form, **worn)
    for name, draw in THINGS.items():
        yield name, draw()
    for letter, ramp in CARDS.items():
        yield f'card_{letter}', card(letter, ramp)


if __name__ == '__main__':
    FOLDER.mkdir(parents=True, exist_ok=True)
    count = 0
    for count, (name, rows) in enumerate(pictures(), start=1):
        (FOLDER / f'{name}.png').write_bytes(write(rows))
    print(f'{count} pictures drawn in {FOLDER}')
