"""How a quib looks: puts body, coat, pattern, eyes and clothes together from the lists in art/.

Traits are ids from those lists. The same traits always give the same pixels, so anyone can
draw a quib again from what is written in its asset. Shapes come from the game (art/forms.json).
"""
import colorsys
import hashlib
import json
import struct
import zlib
from functools import lru_cache
from pathlib import Path

from . import art_fit

CATALOGUE_VERSION = 2
# The fingerprint printed on a mint is a binding to one exact, immutable
# ordered catalogue, not simply whatever files currently have that version.
CATALOGUE_HASHES = {
    1: '8fcbcabba3fc671da27d0d23f9e5edc14173287d34f4a211bd1389aef66e6cd2',
    2: 'fdd41f4b16c3d338b94d8e07f448c10b531bbf4b3c962c2b5f490699c0059ede',
}
CATALOGUE_VERSIONS = tuple(CATALOGUE_HASHES)
RENDER_VERSION = 2  # new live fitting; version 1 remains reproducible for existing assets
CANVAS = 32
BODY = 24  # the game draws bodies on a grid of 24
BODY_X, BODY_Y = 4, 7  # where that grid sits on the canvas; the room above is for hats

ART = Path(__file__).parent / 'art'
FILES = {'coat': 'coats', 'pattern': 'patterns', 'eyes': 'eyes', 'hat': 'hats', 'hat_colour': 'hat_colours',
         'face': 'face', 'neck': 'neck', 'held': 'held', 'back': 'back', 'scene': 'scenes'}
SLOTS = tuple(FILES)
LABELS = {'coat': 'Coat', 'pattern': 'Pattern', 'eyes': 'Eyes', 'hat': 'Hat', 'hat_colour': 'Colour of clothes',
          'face': 'On its face', 'neck': 'Round its neck', 'held': 'Carries', 'back': 'On its back', 'scene': 'Place'}
WORN = ('back', 'neck', 'face', 'held', 'hat')
ANCHOR_OF = {'hat': 'head', 'face': 'eyes', 'neck': 'neck', 'held': 'held', 'back': 'back'}
# Letters for the colours of a layer: everything that needs no escaping in JSON or in a page.
LETTERS = ''.join(chr(n) for n in range(33, 127) if chr(n) not in '."\\&<>\'')

WHITE, CREAM, NIGHT = (255, 255, 255), (255, 250, 228), (44, 22, 84)


# --- The lists ---------------------------------------------------------------

def _fingerprint(found):
    text = json.dumps(found, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


@lru_cache(maxsize=len(CATALOGUE_VERSIONS))
def catalogue(version=CATALOGUE_VERSION):
    """{slot: [item, ...]} in the order that the draw goes by.

    Published draws must always be repeatable. Version 1 is the frozen original
    catalogue. Version 2 keeps every original item, in order, then appends the
    additions in art/v2. Never edit the files of a published version.
    """
    if type(version) is not int or version not in CATALOGUE_VERSIONS:
        raise ValueError(f'Unknown Quib catalogue version: {version!r}')
    if version == 1:
        found = {slot: json.loads((ART / f'{name}.json').read_text(encoding='utf-8'))
                 for slot, name in FILES.items()}
        if _fingerprint(found) != CATALOGUE_HASHES[1]:
            raise ValueError('The original Quib catalogue was changed.')
        return found
    original = catalogue(1)
    found = {}
    for slot, name in FILES.items():
        added = json.loads((ART / 'v2' / f'{name}.json').read_text(encoding='utf-8'))
        items = original[slot] + added
        if len({item['id'] for item in items}) != len(items):
            raise ValueError(f'Duplicate Quib trait id in {slot}.')
        found[slot] = items
    if _fingerprint(found) != CATALOGUE_HASHES[version]:
        raise ValueError(f'The Quib catalogue version {version} was changed.')
    return found


@lru_cache(maxsize=len(CATALOGUE_VERSIONS))
def catalogue_hash(version=CATALOGUE_VERSION):
    """Fingerprint of a particular published catalogue."""
    return _fingerprint(catalogue(version))


def version_for_hash(fingerprint):
    """Identify the exact lists used by a proof; never guess for unknown hashes."""
    if not isinstance(fingerprint, str):
        return None
    return next((version for version, known in CATALOGUE_HASHES.items() if known == fingerprint), None)


@lru_cache(maxsize=1)
def _shapes():
    return json.loads((ART / 'forms.json').read_text(encoding='utf-8'))


def kinds():
    """{kind: [baby, sun form, moon form, thin care form]}"""
    return _shapes()['kinds']


@lru_cache(maxsize=len(CATALOGUE_VERSIONS))
def _by_id(version=CATALOGUE_VERSION):
    return {slot: {item['id']: item for item in items} for slot, items in catalogue(version).items()}


def item(traits, slot, version=CATALOGUE_VERSION):
    """The item in this slot, or None when there is none (or none that we know)."""
    chosen = traits.get(slot) if isinstance(traits, dict) else None
    return _by_id(version)[slot].get(chosen) if isinstance(chosen, str) else None


def takes_colour(traits, version=CATALOGUE_VERSION):
    """Whether anything worn changes with the colour of clothes."""
    return any((item(traits, slot, version) or {}).get('tintable') for slot in WORN)


# --- Colours -----------------------------------------------------------------

def _rgb(text):
    text = text.lstrip('#')
    return tuple(int(text[i:i + 2], 16) for i in range(0, len(text), 2))


def _hex(colour):
    if len(colour) == 4 and colour[3] == 255:
        colour = colour[:3]
    return ''.join(f'{part:02x}' for part in colour)


def _mix(a, b, percent):
    """From a (0) to b (100), in whole numbers so that every computer agrees."""
    percent = max(0, min(100, percent))
    return tuple((a[i] * (100 - percent) + b[i] * percent + 50) // 100 for i in range(3))


def _bright(colour):
    return (299 * colour[0] + 587 * colour[1] + 114 * colour[2]) // 1000


def _light(colour, percent):
    """Lighter. Dark colours first gain strength, because cream alone would turn them grey."""
    most = max(colour) or 1
    vivid = _mix(tuple(part * 255 // most for part in colour), WHITE, 25)
    return _mix(colour, _mix(vivid, CREAM, _bright(colour) * 100 // 190), percent)


def _vivid(colour):
    """The same hue, but as strong as it can be."""
    low, high = min(colour), max(colour)
    return tuple((part - low * 7 // 10) * 255 // max(1, high - low * 7 // 10) for part in colour)


def _dark(colour, percent):
    """Darker and a little towards violet, which keeps shade lively."""
    r, g, b = _mix(colour, NIGHT, percent)
    grey = _bright((r, g, b))
    return tuple(max(0, min(255, part + (part - grey) * percent // 260)) for part in (r, g, b))


def _hue(degrees, strength=62, value=100):
    r, g, b = colorsys.hsv_to_rgb((degrees % 360) / 360, strength / 100, value / 100)
    return int(r * 255 + .5), int(g * 255 + .5), int(b * 255 + .5)


def _along(stops, place, whole):
    """The colour at `place` of `whole` on a run of colours."""
    if len(stops) == 1 or whole <= 0:
        return stops[0]
    at = max(0, min(whole, place)) * 100 * (len(stops) - 1) // whole
    step = min(at // 100, len(stops) - 2)
    return _mix(stops[step], stops[step + 1], at - step * 100)


def _apart(colour, other, least, *, ensure=False):
    """`colour`, made lighter or darker until it stands out from `other`."""
    goal = CREAM if _bright(other) < 118 else NIGHT
    for percent in range(0, 101, 10):
        moved = _mix(colour, goal, percent)
        if abs(_bright(moved) - _bright(other)) >= least:
            return moved
    if ensure:
        # Some of the new mid-tone coats are too close to the violet-night
        # endpoint. Continue toward the appropriate extreme for readable eyes.
        extreme = WHITE if _bright(other) < 118 else (0, 0, 0)
        for percent in range(10, 101, 10):
            adjusted = _mix(moved, extreme, percent)
            if abs(_bright(adjusted) - _bright(other)) >= least:
                return adjusted
        return extreme
    return moved


def _noise(*parts):
    """A steady number from 0 to 999 for these parts: the same everywhere, unlike random."""
    n = 2166136261
    for part in parts:
        for byte in str(part).encode() + b'/':
            n = (n ^ byte) * 16777619 % 4294967296
    n = (n ^ (n >> 15)) * 2246822519 % 4294967296
    return (n ^ (n >> 13)) % 1000


# --- Layers of pixels --------------------------------------------------------

def _clear():
    return [[None] * CANVAS for _ in range(CANVAS)]


def _put(layer, x, y, colour):
    """Lays a colour (3 or 4 parts) over what is there."""
    if not (0 <= x < CANVAS and 0 <= y < CANVAS):
        return
    alpha = colour[3] if len(colour) == 4 else 255
    below = layer[y][x]
    if alpha == 255 or below is None:
        layer[y][x] = tuple(colour[:3]) + (alpha,)
        return
    left = below[3] * (255 - alpha) // 255
    total = alpha + left
    if total:
        layer[y][x] = tuple((colour[i] * alpha + below[i] * left) // total for i in range(3)) + (total,)


def _lay(under, over):
    for y in range(CANVAS):
        for x in range(CANVAS):
            if over[y][x] is not None:
                _put(under, x, y, over[y][x])
    return under


def _as_layer(layer):
    """What the game reads: rows of letters and what each letter stands for."""
    letters, rows = {}, []
    for line in layer:
        row = ''
        for colour in line:
            if colour is None or colour[3] == 0:
                row += '.'
                continue
            if colour not in letters:
                letters[colour] = LETTERS[len(letters)] if len(letters) < len(LETTERS) else _nearest(letters, colour)
            row += letters[colour]
        rows.append(row)
    first = {}
    for colour, letter in letters.items():
        first.setdefault(letter, _hex(colour))
    return {'rows': rows, 'colours': first}


def _nearest(letters, colour):
    return letters[min(letters, key=lambda known: sum((a - b) ** 2 for a, b in zip(known, colour)))]


# --- Body: coat and pattern --------------------------------------------------

BODY_LETTERS = 'onwlbdfg'


class _Body:
    """One form with a coat on: works out the colour of every cell of the 24x24 grid."""

    def __init__(self, traits, form, *, render_version=RENDER_VERSION):
        self.render_version = render_version
        self.form, self.shape = form, _shapes()['forms'][form]
        self.rows = self.shape['rows']
        self.coat = item(traits, 'coat') or {}
        self.pattern = None if form == 'egg' else item(traits, 'pattern')
        self.eyes = item(traits, 'eyes') or {}
        self.extras = {letter: n for n, group in enumerate(self.shape['extras']) for letter in group}
        self.own = {letter: _rgb(colour) for letter, colour in self.shape['palette'].items()}
        self.skin = [(x, y) for y, row in enumerate(self.rows) for x, letter in enumerate(row)
                     if letter in BODY_LETTERS and letter not in self.extras]
        # Feet and arms are left out, so that patterns and colour runs follow the round part.
        main = [(x, y) for x, y in self.skin if self.rows[y][x] not in 'fg']
        self.top, self.bottom = min(y for _, y in main), max(y for _, y in main)
        self.spans = {}
        for x, y in main:
            left, right = self.spans.get(y, (x, x))
            self.spans[y] = (min(left, x), max(right, x))
        self.wide = {y: (len(row) - len(row.lstrip('.')), len(row.rstrip('.')) - 1) for y, row in enumerate(self.rows) if row.strip('.')}
        self.base = [_rgb(colour) for colour in self.coat.get('base', [])] or [self.own['b']]
        self.effect = self.coat.get('effect', '')

    def colour_at(self, x, y):
        """Colour of the coat here, before light and shade."""
        high = self.bottom - self.top
        if self.effect == 'rainbow':
            left, right = self.spans.get(y, (4, 19))
            bend = abs(2 * x - left - right) ** 2 // 40
            return _hue(((y - self.top + bend) * 330 // max(1, high + 5)) + 345, 58, 100)
        if self.effect == 'opal':
            return _hue(150 + (x * 23 + y * 31 + _noise('opal', x // 3, y // 3) // 8) % 230, 30, 100)
        return _along(self.base, y - self.top, high)

    def cell(self, x, y):
        letter = self.rows[y][x]
        if letter == '.':
            return None
        if letter in self.extras:
            colour = self._extra(letter, x, y)
            mark = self._mark(x, y, colour, self.wide)
            return _mix(colour, mark, 70) if mark else colour
        if not self.coat.get('base'):
            colour = self.own[letter]
            mark = self._mark(x, y, self.own['b']) if letter in 'lbd' else None
            return _shaded(mark, letter) if mark else colour
        plain = self.colour_at(x, y)
        if letter in 'on' and self.coat.get('rim'):
            return _rgb(self.coat['rim'][0 if letter == 'o' else 1])
        mark = self._mark(x, y, plain) if letter in 'lbd' else None
        colour = _shaded(mark or plain, letter, self.coat.get('depth', 100))
        return colour if mark or letter not in 'wlbd' else self._shine(x, y, letter, colour)

    def _extra(self, letter, x, y):
        """Petals, leaves and wings: their own light and dark, in the second colours of the coat."""
        own = self.own[letter]
        if not self.coat.get('accent'):
            return own
        group = self.extras[letter]
        colours = [_rgb(colour) for colour in self.coat['accent']]
        colour = colours[group % len(colours)]
        if self.effect == 'rainbow':
            colour = _hue(x * 15 + y * 9 + group * 90, 60, 98)
        lights = sorted({_bright(self.own[other]) for other in self.shape['extras'][group]})
        low, high = lights[0], lights[-1]
        if high - low < 30:
            place = 60
        else:
            place = 12 + (_bright(own) - low) * 76 // (high - low)
        return _dark(colour, (55 - place)) if place < 55 else _light(colour, (place - 55) * 3 // 2)

    def _shine(self, x, y, letter, colour):
        """What makes the special coats special."""
        effect, low = self.effect, y - self.top
        if effect in ('stars', 'lava') and self.form != 'egg' and self._near_face(x, y):
            return colour  # stars and cracks would hide the eyes
        if effect == 'metal':
            band = (x + low * 2) % 17
            return _light(colour, 78) if band == 3 else _light(colour, 42) if band in (2, 4, 8) else colour
        if effect in ('stars', 'night'):
            n = _noise('star', x, y)
            if n < 45:
                return WHITE
            if n < 120:
                return _light(colour, 48)
            cloud = (x * 3 + low * 5 + _noise('cloud', x // 4, y // 3) // 60) % 19
            return _mix(colour, _rgb(self.coat['accent'][0]), 42) if effect == 'stars' and cloud < 6 else colour
        if effect == 'lava':
            crack = (x * 5 + low * 3 + _noise('lava', x // 2, y // 2) // 140) % 13
            if crack in (0, 1) and letter != 'w':
                return _along([_rgb('ffe66b'), _rgb('ff9a2e'), _rgb('ff4b1f')], low, self.bottom - self.top)
            return colour
        if effect == 'gem':
            left, right = self.spans.get(y, (4, 19))
            side = (2 * x - left - right) * 5 // max(1, right - left + 1)
            facet = (side + 7 + low // 3 * 3 + ((x + low) // 4)) % 4
            return (_light(colour, 66), colour, _light(colour, 30), _dark(colour, 16))[facet]
        if effect == 'aurora':
            wave = (x * 2 + _noise('wave', x // 2) // 120 + low * 3) % 16
            return _light(colour, 45) if wave == 0 else _light(colour, 22) if wave in (1, 2) else colour
        if effect == 'pearl':
            tone = _hue(300 + (x * 14 - low * 17) % 200, 34, 100)
            return _mix(colour, tone, 48)
        if effect == 'ghost':
            return colour + (max(150, 245 - low * 9),)
        return colour

    # --- Pattern

    def _mark(self, x, y, plain, spans=None):
        """The colour of the pattern in this cell, or None."""
        spans = spans or self.spans
        if not self.pattern or y not in spans:
            return None
        face = self._near_face(x, y)
        if face == 2:
            return None
        left, right = spans[y]
        width = max(1, right - left)
        # u: -100 left edge to 100 right edge, v: 0 top to 100 bottom.
        across = (2 * x - left - right) * 100 // width
        u, v = across, (y - min(spans)) * 100 // max(1, max(spans) - min(spans))
        found = _pattern(self.pattern['shape'], x - left, x, y - self.top, u, v, right - x)
        if found is None or found is False:
            return None
        colours = self.pattern.get('colours', ['dark'])
        colour = self._pattern_colour(colours[int(found) % len(colours)] if found is not True else colours[0], plain)
        return _mix(plain, colour, 62) if face else colour

    def _pattern_colour(self, name, plain):
        if name == 'dark':
            return _light(plain, 34) if _bright(plain) < 80 else _dark(plain, 46)
        if name == 'light':
            return _light(plain, 72) if _bright(plain) < 200 else _dark(plain, 26)
        if name == 'accent':
            accents = self.coat.get('accent')
            colour = _rgb(accents[0]) if accents else _rgb(self.shape['tint'][0])
            return _apart(colour, plain, 55)
        colour = _rgb(name)
        return colour if sum(abs(a - b) for a, b in zip(colour, plain)) >= 100 else _apart(colour, plain, 45)

    def _near_face(self, x, y):
        """2 on or right beside eyes and mouth, 1 between them, 0 elsewhere."""
        (lx, ly), (rx, ry), (mx, my) = self.shape['face'][:3]
        wide = 5 if self.shape['open_eyes'] == 'wide' else 4
        if ly - 1 <= y <= ly + 5 and (lx - 1 <= x <= lx + wide or rx - 1 <= x <= rx + wide):
            return 2 if ly <= y <= ly + 4 and (lx <= x < lx + wide or rx <= x < rx + wide) else 1
        if my - 1 <= y <= my + 2 and mx - 1 <= x <= mx + 4:
            return 2 if y <= my + 1 else 1
        return 1 if lx <= x < rx + wide and ly + 1 <= y <= my else 0

    # --- Face

    def tint(self):
        """Halo, eyes, glow in the eyes, cheeks, sparks: the five colours the game needs for the face."""
        halo, eye, glow, cheek, spark = (_rgb(colour) for colour in self.shape['tint'])
        if self.form != 'egg':
            spot = self.colour_at(12, self.shape['eyes'][1]) if self.coat.get('base') else self.own['b']
            eye = _rgb(self.eyes['eye']) if self.eyes.get('eye') else eye
            glow = _rgb(self.eyes['glow']) if self.eyes.get('glow') else glow
            if _bright(spot) >= 105:
                eye = _apart(eye, spot, 95, ensure=self.render_version >= 2)
            else:  # on a dark coat the eyes shine in their own colour
                eye, glow = _apart(_light(_vivid(glow), 20), spot, 105, ensure=self.render_version >= 2), _dark(glow, 45)
            if self.coat.get('base'):
                cheek = _mix(_rgb(self.eyes.get('cheek', 'ff7f96')), spot, 22)
        if self.coat.get('base'):
            mid = self.colour_at(12, (self.top + self.bottom) // 2)
            halo = _rgb(self.coat['halo']) if self.coat.get('halo') else _light(mid, 12)
            if _bright(halo) < 90:
                halo = _light(_rgb(self.coat['accent'][0]), 15)
            spark = _light(halo, 60)
        return [_hex(colour) for colour in (halo, eye, glow, cheek, spark)]


def _shaded(colour, letter, depth=100):
    """Light and shade for one letter of a body. Dark coats get less light, or they turn grey."""
    lit = 30 + _bright(colour) // 6
    if letter == 'b':
        return colour
    if letter == 'w':
        return _mix(colour, WHITE, 45 + _bright(colour) // 5)
    if letter == 'l':
        return _light(colour, lit * depth // 130)
    if letter in 'df':
        return _dark(colour, 24 * depth // 100)
    if letter == 'o':
        return _light(colour, 34 if _bright(colour) < 170 else 20) if depth else colour
    return _dark(colour, 52)


# Patterns. Each gets a cell and says None or which of the pattern's colours goes there.
# i, j: cells from the left edge and from the top. k: cells to the right edge. x: cell on the grid.
def _pattern(shape, i, x, j, u, v, k):
    side = min(i, k)
    bend = u * u // 2600  # rings sag in the middle, like on a ball
    if shape == 'speckles':
        return _noise('speck', x, j) < 130 or None
    if shape == 'belly':
        return u * u // 40 + (v - 92) ** 2 // 5 < 110 or None
    if shape == 'dipped':
        return v > 72 + _noise('dip', x // 2) // 90 or None
    if shape == 'cap':
        return v + u * u // 420 < 25 or None
    if shape == 'rings':
        return (j - 1 + bend) % 4 == 3 or None
    if shape == 'spots':
        row = (j + 1) // 4
        a, b = (x + 1 + row % 2 * 3) % 6, (j + 1) % 4
        return (a in (1, 2) and b in (1, 2)) or None
    if shape == 'patches':
        n = _noise('cow', (x + (j // 4) * 2) // 5, j // 4)
        corner = (x + (j // 4) * 2) % 5 in (0, 4) and j % 4 in (0, 3)
        return (n < 430 and not corner) or None
    if shape == 'tiger':
        reach = 5 - (j // 3) % 2 * 2
        return (j % 3 == 1 and side < reach) or (v < 25 and abs(u) < 60 and x % 3 == 0) or None
    if shape == 'blaze':
        return abs(2 * x - 23) <= (3 if v < 55 else 9 if v > 80 else 1) or None
    if shape == 'slant':
        return (x + j) % 6 in (0, 1) or None
    if shape == 'halves':
        return 2 * x > 23 or None
    if shape == 'checks':
        return ((x // 2) + (j // 2)) % 2 == 0 or None
    if shape == 'zigzag':
        return (j + abs(x % 6 - 3)) % 5 == 0 or None
    if shape == 'waves':
        n = (j + (0, 0, 1, 2, 2, 1)[x % 6]) % 6
        return 0 if n in (0, 1) else 1 if n == 2 else None
    if shape == 'leopard':
        a, b = (x + (j // 5) * 3) % 6, j % 5
        return 1 if (a, b) in ((2, 2), (3, 2)) else 0 if (a in (2, 3) and b in (1, 3)) or (a in (1, 4) and b == 2) else None
    if shape == 'scales':
        a, b = (x + (j // 3) % 2 * 2) % 4, j % 3
        return 0 if (b == 2 and a in (1, 2)) or (b == 1 and a in (0, 3)) else 1 if b == 0 and a in (1, 2) else None
    if shape == 'hearts':
        a, b = (x + 1 + (j // 5) % 2 * 3) % 7, j % 5
        return (a, b) in ((0, 0), (1, 0), (3, 0), (4, 0), (0, 1), (1, 1), (2, 1), (3, 1), (4, 1), (1, 2), (2, 2), (3, 2), (2, 3)) or None
    if shape == 'stars':
        a, b = (x + (j // 5) % 2 * 3 + 2) % 7, j % 5
        return 1 if (a, b) == (2, 2) else 0 if abs(a - 2) + abs(b - 2) == 1 else None
    if shape == 'swirls':
        a, b = (x + (j // 6) * 3) % 7, j % 6
        return b < 5 and a < 6 and ('.0000.', '0....0', '0.00.0', '0.0..0', '0..00.')[b][a] == '0' or None
    if shape == 'circuit':
        a, b = x % 8, j % 6
        if (a, b) in ((2, 1), (6, 4)):
            return 1
        return 0 if (b == 1 and a > 2) or (b == 4 and a < 6) or (a == 0 and b in (2, 3)) else None
    if shape == 'mosaic':
        cx, cy = (x + (j // 4) * 2) // 4, j // 4
        lead = (x + (j // 4) * 2) % 4 == 0 or j % 4 == 0
        return 0 if lead else 1 + _noise('glass', cx, cy) % 5
    if shape == 'ribbon':
        n = (x + j * 2 + (0, 1, 1, 0, -1, -1)[x % 6]) % 18
        return n // 2 if n < 12 else None
    if shape == 'runes':
        signs = ('0.0/000/0.0', '.0./0.0/.0.', '00./.0./.00', '0../00./0.0', '000/.0./.0.', '.00/0../.00')
        a, b, cell = (x + (j // 4) * 2) % 5, j % 4, _noise('rune', (x + (j // 4) * 2) // 5, j // 4) % 6
        if 26 < v < 66:
            return None  # the signs run round the head and round the belly, on dark bands
        return 0 if a < 3 and b < 3 and signs[cell].split('/')[b][a] == '0' else 1
    if shape == 'flames':
        lick = (0, 14, 30, 18, 6, 22, 38, 20)[x % 8]
        return 1 if v > 92 - lick else 0 if v > 76 - lick else None
    # New shapes are disjoint from the original catalogue's names.
    from .art_patterns_v2 import pattern as new_pattern

    return new_pattern(shape, i, x, j, u, v, k)


# --- Clothes -----------------------------------------------------------------
# A wearable is {id, name, level, grid, palette, anchor: [column, row]} with, where needed:
#   tintable  letters "1" light, "2" base, "3" shade that take the colour of clothes
#   behind    a second grid of the same size that goes behind the body (wings, long hair, the back of a ring)
#   stretch   [left, right] columns that repeat until the thing is as wide as this form's head or neck;
#             spare: so many cells wider than that
#   clip      true for neck things that only show where there is a body (a scarf that wraps round)
#   shift     {form: [dx, dy]}
#   keeps_top true for a hat that leaves the sprout, flower or curl on the head in sight
#   worn      how the title puts it, when "in a <name>" does not read well
# An anchor column of half the width puts an even-sized thing exactly in the middle.

def _worn_colours(thing, colour):
    """Palette of a wearable, with its cloth in the chosen colour."""
    palette = {letter: _rgb(value) for letter, value in thing.get('palette', {}).items()}
    if colour:
        for letter, part in zip('123', ('light', 'base', 'shade')):
            if letter in thing.get('tintable', []):
                palette[letter] = _rgb(colour[part])
    return palette


def _fit(rows, stretch, width):
    """Repeats (or leaves out) the two columns that may stretch, so that a collar goes all the way round."""
    change = width - len(rows[0])
    left, right = stretch
    first, second = change // 2, change - change // 2
    if change >= 0:
        return [row[:left] + row[left] * first + row[left:right] + row[right] * second + row[right:] for row in rows], first
    return [row[:left] + row[left - first:right + second + 1] + row[right + 1:] for row in rows], first


def _dress(layer, thing, slot, form, colour, part='grid', body=None):
    """Draws a wearable at its place on this form."""
    rows = thing.get(part)
    if not rows:
        return
    shape = _shapes()['forms'][form]
    x, y = shape[ANCHOR_OF[slot]]
    move = thing.get('shift', {}).get(form, [0, 0])
    column, line = thing['anchor']
    if thing.get('stretch'):
        rows, added = _fit(rows, thing['stretch'], shape['head_width' if slot == 'hat' else 'neck_width'] + thing.get('spare', 0))
        column += added
    x, y = BODY_X + x + move[0] - column, BODY_Y + y + move[1] - line
    palette = _worn_colours(thing, colour)
    for dy, row in enumerate(rows):
        for dx, letter in enumerate(row):
            if letter == '.' or letter not in palette:
                continue
            on_body = body is None or (0 <= y + dy < CANVAS and 0 <= x + dx < CANVAS and body[y + dy][x + dx] is not None)
            if on_body:
                _put(layer, x + dx, y + dy, palette[letter])


def _marks(layer, body, part):
    """Lashes, freckles and patches that belong to the eyes, the same on both sides."""
    eyes = body.eyes.get(part)
    if not eyes:
        return
    (lx, ly), (rx, _) = body.shape['face'][:2]
    wide = 5 if body.shape['open_eyes'] == 'wide' else 4
    drop = 1 if body.shape['open_eyes'] == 'calm' else 0
    tint = [_rgb(colour) for colour in body.tint()]
    base = body.colour_at(12, ly + 2) if body.coat.get('base') else body.own['b']
    named = {'eye': tint[1], 'glow': tint[2], 'cheek': tint[3], 'dark': _dark(base, 45), 'light': _light(base, 70)}
    for dx, dy, colour in eyes:
        colour = named.get(colour) or _rgb(colour)
        y = ly + dy + (drop if dy < 0 else 0)
        for x in (lx + dx, rx + wide - 1 - dx):
            if 0 <= x < BODY and 0 <= y < BODY and body.rows[y][x] != '.':
                _put(layer, BODY_X + x, BODY_Y + y, colour)


def _legacy_layers(traits, form, *, render_version=1):
    """(under, over): what is drawn before the face and after it."""
    body = _Body(traits, form, render_version=render_version)
    under, over, skin = _clear(), _clear(), _clear()
    things = {slot: item(traits, slot) for slot in WORN} if form != 'egg' else {}
    colour = item(traits, 'hat_colour')
    hidden = set()
    if things.get('hat') and not things['hat'].get('keeps_top'):
        hidden = {(x, y) for left, top, wide, high in body.shape['tuck']
                  for x in range(left, left + wide) for y in range(top, top + high)}
    for y in range(BODY):
        for x in range(BODY):
            found = body.cell(x, y)
            if found and (x, y) not in hidden:
                _put(skin, BODY_X + x, BODY_Y + y, found)
    for slot in WORN:
        if things.get(slot):
            _dress(under, things[slot], slot, form, colour, 'behind')
    if things.get('back'):
        _dress(under, things['back'], 'back', form, colour)
    _lay(under, skin)
    if things.get('neck'):
        _dress(under, things['neck'], 'neck', form, colour, body=skin if things['neck'].get('clip') else None)
    if form != 'egg':
        _marks(under, body, 'under')
        _marks(over, body, 'over')
    for slot in ('face', 'hat', 'held'):
        if things.get(slot):
            _dress(over, things[slot], slot, form, colour)
    return under, over, body.tint()


def _fitted_dress(layer, thing, placement, colour, part='grid', body=None):
    """Draw a fitted part, with the same positioning for its front and rear."""
    palette = _worn_colours(thing, colour)
    for x, y, letter in placement.pixels(part):
        if letter in palette and (body is None or body[y][x] is not None):
            _put(layer, x, y, palette[letter])


def _fitted_layers(traits, form):
    body = _Body(traits, form)
    under, over, skin = _clear(), _clear(), _clear()
    things = {slot: found for slot in WORN if (found := item(traits, slot))} if form != 'egg' else {}
    colour = item(traits, 'hat_colour')
    if not things:
        # Preserve bare bodies and eggs, including all original shading.
        return _legacy_layers(traits, form, render_version=RENDER_VERSION)
    mouths = _shapes()['mouths']
    placements = {slot: art_fit.place(
        thing, slot, form, body.shape, CANVAS, BODY_X, BODY_Y,
        len(mouths[body.shape['happy_mouth']]), _fit, outfit=things,
    ) for slot, thing in things.items()}
    for y in range(BODY):
        for x in range(BODY):
            found = body.cell(x, y)
            if found:
                _put(skin, BODY_X + x, BODY_Y + y, found)
    # Never erase the form's sprout, petals, horns or curl in a large
    # rectangle. The hat will naturally hide only the pixels it covers.
    for slot in WORN:
        if slot in things:
            _fitted_dress(under, things[slot], placements[slot], colour, 'behind')
    if 'back' in things:
        _fitted_dress(under, things['back'], placements['back'], colour)
    _lay(under, skin)
    if 'neck' in things:
        _fitted_dress(under, things['neck'], placements['neck'], colour,
                      body=skin if things['neck'].get('clip') else None)
    _marks(under, body, 'under')
    _marks(over, body, 'over')
    # A headpiece stays behind face accessories. Held things are constrained
    # to the side, so a staff or balloon cannot wipe out the eyes.
    order = ('hat', 'face', 'held')
    hat = things.get('hat', {})
    # A wraparound transparent helmet is physically in front of glasses.
    # Conventional hats are above the eyes and can sit behind their frames.
    if hat and hat['anchor'][1] < len(hat['grid']) - 2 and any(
        len(value.lstrip('#')) == 8 and _rgb(value)[3] < 255 for value in hat['palette'].values()
    ):
        order = ('face', 'hat', 'held')
    for slot in order:
        if slot in things:
            _fitted_dress(over, things[slot], placements[slot], colour)
    return under, over, body.tint()


def _layers(traits, form, *, render_version=RENDER_VERSION):
    """Two game layers, with an explicit historical renderer for old art."""
    if render_version == 1:
        return _legacy_layers(traits, form)
    if render_version == RENDER_VERSION:
        return _fitted_layers(traits, form)
    raise ValueError(f'Unknown art renderer: {render_version}')


# --- What others use ---------------------------------------------------------

def look(traits, form, *, render_version=RENDER_VERSION):
    under, over, tint = _layers(traits, form, render_version=render_version)
    return {'under': _as_layer(under), 'over': _as_layer(over), 'tint': tint}


def looks(traits, *, render_version=RENDER_VERSION):
    """Everything the game needs to draw this quib: the egg and the four forms of its kind."""
    return {form: look(traits, form, render_version=render_version) for form in ['egg', *kinds()[traits['kind']]]}


def egg_looks(traits, *, render_version=RENDER_VERSION):
    """Only the egg, for a quib that has not hatched. Its coat shows, nothing else."""
    return {'egg': look(traits, 'egg', render_version=render_version)}


def describe(traits):
    """[(slot, name, level)] of what this quib has."""
    found = [(slot, item(traits, slot)) for slot in SLOTS]
    return [(LABELS[slot], thing['name'], thing['level']) for slot, thing in found
            if thing and (slot != 'hat_colour' or takes_colour(traits))]


def title(traits):
    """A short name, such as "Moss Fernquib in a Wizard hat"."""
    coat = item(traits, 'coat')
    kind = str(traits.get('kind', 'quib')).capitalize()
    start = f"{coat['name']} {kind}" if coat else kind
    for slot, link in (('hat', 'in'), ('face', 'with'), ('neck', 'with'), ('held', 'with'), ('back', 'with')):
        thing = item(traits, slot)
        if thing:
            name = thing['name']
            many = name.endswith('s') and not name.endswith('ss')
            article = '' if many else 'an ' if name[0] in 'AEIOUaeiou' else 'a '
            full = f"{start} {thing.get('worn') or f'{link} {article}{name}'}"
            if len(full) <= 60:
                return full
    return start[:60]


def _face(layer, body):
    """Open eyes, a happy mouth and cheeks, as the game draws them."""
    shapes, shape = _shapes(), body.shape
    _, eye, glow, cheek, _ = (_rgb(colour) for colour in body.tint())
    ink = {'k': eye, 'i': glow, 'w': WHITE, 'p': _rgb('ff7d86')}
    left, right, mouth, *cheeks = shape['face']
    for x, y in cheeks:
        for dx in (0, 1):
            _put(layer, BODY_X + x + dx, BODY_Y + y, cheek + (217,))
    eyes, smile = shapes['eyes'][shape['open_eyes']], shapes['mouths'][shape['happy_mouth']]
    for (x, y), rows in ((left, eyes), (right, eyes), (mouth, smile)):
        for dy, row in enumerate(rows):
            for dx, letter in enumerate(row):
                if letter != '.':
                    _put(layer, BODY_X + x + dx, BODY_Y + y + dy, ink[letter])


def _whole(traits, form, scene, *, render_version=RENDER_VERSION):
    under, over, tint = _layers(traits, form, render_version=render_version)
    if form != 'egg':
        _face(under, _Body(traits, form, render_version=render_version))
    quib = _lay(under, over)
    place = item(traits, 'scene') if scene and form != 'egg' else None
    if not place:
        return quib
    ground = _scene(place)
    _halo(ground, _rgb(tint[0]))
    _shadow(ground)
    return _lay(ground, quib)


def picture(traits, form, scale=16, scene=True, *, render_version=RENDER_VERSION):
    """PNG of the quib, awake and happy; clear behind it when there is no scene."""
    return _png(_whole(traits, form, scene, render_version=render_version), scale)


def icon(traits, form, *, render_version=RENDER_VERSION):
    """The same at 32x32, for the asset."""
    return picture(traits, form, scale=1, render_version=render_version)


def _png(layer, scale):
    lines = b''
    for row in layer:
        line = b''.join(bytes(colour or (0, 0, 0, 0)) * scale for colour in row)
        lines += (b'\0' + line) * scale
    side = CANVAS * scale

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', side, side, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(lines, 9)) + chunk(b'IEND', b''))


# --- Places ------------------------------------------------------------------

def _halo(layer, colour):
    """Soft light round the quib, in steps like in the game."""
    for y in range(CANVAS):
        for x in range(CANVAS):
            far = (2 * x - 31) ** 2 + (2 * y - 40) ** 2
            if far < 1000:
                _put(layer, x, y, colour + ((1000 - far) // 125 * 11,))


def _shadow(layer):
    for y, left, right in ((28, 9, 22), (29, 7, 24), (30, 10, 21)):
        for x in range(left, right + 1):
            _put(layer, x, y, (16, 10, 44, 62))


@lru_cache(maxsize=64)
def _painted(text):
    layer = _clear()
    for n, step in enumerate(json.loads(text)):
        PAINT[step['do']](layer, step, n)
    return tuple(tuple(row) for row in layer)


def _scene(place):
    return [list(row) for row in _painted(json.dumps(place['paint']))]


def _sky(layer, step, n):
    """A run of colours from top to bottom (`from`, `to` rows), roughened where they meet."""
    stops, first, last = [_rgb(c) for c in step['stops']], step.get('from', 0), step.get('to', CANVAS - 1)
    for y in range(first, last + 1):
        for x in range(CANVAS):
            rough = ((x + y) % 2) * step.get('rough', 1)
            place = (y - first + rough) // 2 * 2 if last - first > 7 else y - first
            _put(layer, x, y, _along(stops, place, last - first))


def _disc(layer, step, n):
    """Sun, moon or planet, with rings of light round it."""
    x0, y0 = step['at']
    r, colour, glow = step['r'], _rgb(step['colour']), step.get('glow', 0)
    bite = step.get('bite')
    for y in range(CANVAS):
        for x in range(CANVAS):
            far = (2 * (x - x0)) ** 2 + (2 * (y - y0)) ** 2
            if far <= (2 * r + 1) ** 2 - 2:
                if bite and (2 * (x - x0 - bite[0])) ** 2 + (2 * (y - y0 - bite[1])) ** 2 <= (2 * r + 1) ** 2 - 2:
                    continue
                shade = _rgb(step['shade']) if 'shade' in step and (x - x0) + (y - y0) > r // 2 else colour
                _put(layer, x, y, shade)
            elif glow and far <= (2 * (r + glow) + 1) ** 2:
                near = far <= (2 * (r + glow // 2) + 1) ** 2
                _put(layer, x, y, colour[:3] + (70 if near else 34,))


def _dots(layer, step, n):
    """Stars, snow, petals, bubbles: single cells in chosen colours."""
    first, last = step.get('from', 0), step.get('to', CANVAS - 1)
    colours = [_rgb(c) for c in step['colours']]
    for i in range(step['n']):
        x, y = _noise('x', n, i) * CANVAS // 1000, first + _noise('y', n, i) * (last - first + 1) // 1000
        colour = colours[i % len(colours)]
        _put(layer, x, y, colour)
        if step.get('big') and i % step['big'] == 0:
            faint = tuple(colour[:3]) + (120,)
            for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                _put(layer, x + dx, y + dy, faint)


def _ridge(layer, step, n):
    """Hills, dunes or peaks, filled to the bottom, with a lit edge."""
    colour, edge = _rgb(step['colour']), _rgb(step['edge']) if 'edge' in step else None
    low = _rgb(step['low']) if 'low' in step else colour
    wide, tall, y0 = step.get('wide', 9), step.get('tall', 3), step['y']
    for x in range(CANVAS):
        a, part = (x + step.get('move', 0)) // wide, (x + step.get('move', 0)) % wide
        h0, h1 = _noise('ridge', n, a) * tall // 999, _noise('ridge', n, a + 1) * tall // 999
        if step.get('sharp'):
            h0, h1 = (0, tall) if a % 2 else (tall, 0)
            h0, h1 = h0 * (6 + a * 7 % 5) // 10, h1 * (6 + (a + 1) * 7 % 5) // 10
            rise = part * 100 // wide
        else:
            rise = part * part * (3 * wide - 2 * part) * 100 // wide ** 3
        top = y0 - (h0 * (100 - rise) + h1 * rise + 50) // 100
        for y in range(max(0, top), CANVAS):
            deep = y - top
            _put(layer, x, y, edge if edge and deep < step.get('thick', 1) else _along([colour, low], deep, CANVAS - top))


def _stamp(layer, step, n):
    """Small pictures (trees, houses, shells) at the given places."""
    palette = {letter: _rgb(c) for letter, c in step['palette'].items()}
    for x0, y0 in step['at']:
        for dy, row in enumerate(step['grid']):
            for dx, letter in enumerate(row):
                if letter != '.':
                    _put(layer, x0 + dx, y0 + dy, palette[letter])


def _streaks(layer, step, n):
    """Rain, falling stars, grass: short slanted lines."""
    dx, dy = step.get('way', [-1, 2])
    colour, first, last = _rgb(step['colour']), step.get('from', 0), step.get('to', CANVAS - 1)
    for i in range(step['n']):
        x, y = _noise('sx', n, i) * CANVAS // 1000, first + _noise('sy', n, i) * (last - first + 1) // 1000
        for part in range(step.get('long', 3)):
            _put(layer, x + part * dx // max(1, dy), y + part, colour) if dy else _put(layer, x + part, y, colour)


def _curtain(layer, step, n):
    """Northern lights: hanging folds that fade towards the ground."""
    colours = [_rgb(c) for c in step['colours']]
    for x in range(CANVAS):
        sway = (0, 1, 2, 3, 3, 2, 1, 0, -1, -2, -2, -1)[(x * 2 // 3 + n * 5) % 12]
        top = step['y'] + sway
        for y in range(top, top + step['tall']):
            deep = y - top
            strong = step.get('strong', 210) * (step['tall'] - deep) // step['tall']
            if (x + n) % 3 == 0:
                strong = strong * 6 // 10
            _put(layer, x, y, _along(colours, deep, step['tall']) + (strong if deep else strong // 2,))


def _arc(layer, step, n):
    """A rainbow round a point."""
    x0, y0 = step['at']
    colours, r, band = [_rgb(c) for c in step['colours']], step['r'], step.get('band', 1)
    for y in range(CANVAS):
        for x in range(CANVAS):
            far = (2 * (x - x0) + 1) ** 2 + (2 * (y - y0) + 1) ** 2
            for i, colour in enumerate(colours):
                outer, inner = 2 * (r - i * band), 2 * (r - (i + 1) * band)
                if inner * inner < far <= outer * outer:
                    _put(layer, x, y, colour + (step.get('strong', 235),))


def _rays(layer, step, n):
    """Beams that fan out from a point."""
    x0, y0 = step['at']
    colour, count = _rgb(step['colour']), step.get('n', 12)
    for y in range(step.get('from', 0), step.get('to', CANVAS - 1) + 1):
        for x in range(CANVAS):
            dx, dy = 2 * (x - x0) + 1, 2 * (y - y0) + 1
            size = abs(dx) + abs(dy)
            turn = dx * 100 // size if dy >= 0 else (200 - dx * 100 // size if dx >= 0 else -200 - dx * 100 // size)
            if (turn + 400) * count // 400 % 2 == 0:
                _put(layer, x, y, colour + (step.get('strong', 60),))


def _water(layer, step, n):
    """Sea or pond: a run of colours with broken lines of light."""
    _sky(layer, {'stops': step['stops'], 'from': step['y'], 'to': step.get('to', CANVAS - 1), 'rough': 0}, n)
    glint, middle = _rgb(step['glint']), step.get('path')
    for y in range(step['y'], step.get('to', CANVAS - 1) + 1):
        for x in range(CANVAS):
            near = middle is not None and abs(x - middle) <= 1 + (y - step['y']) // 2
            if _noise('glint', n, x // 3, y) < (560 if near else 110):
                _put(layer, x, y, glint + (210 if near else 120,))


def _net(layer, step, n):
    """A floor of glowing lines that runs to the horizon."""
    colour, y0 = _rgb(step['colour']), step['y']
    lines = {y0, y0 + 1, y0 + 3, y0 + 6, y0 + 10, y0 + 15}
    for y in range(y0, CANVAS):
        deep = y - y0 + 1
        for x in range(CANVAS):
            across = (2 * x - 31) * 12 // (deep + 5)
            after = (2 * x - 29) * 12 // (deep + 5)
            if y in lines or across // 12 != after // 12:
                _put(layer, x, y, colour + (min(255, 120 + deep * 14),))


def _frame(layer, step, n):
    """A fine edge with bright corners, for the rarest places."""
    line, corner, last = _rgb(step['colour']), _rgb(step['corner']), CANVAS - 1
    for i in range(CANVAS):
        near = min(i, last - i)
        for x, y in ((i, 0), (i, last), (0, i), (last, i)):
            _put(layer, x, y, corner if near < 4 else line)
    for x in (1, last - 1):
        for y in (1, last - 1):
            _put(layer, x, y, corner)


PAINT = {'sky': _sky, 'disc': _disc, 'dots': _dots, 'ridge': _ridge, 'stamp': _stamp, 'streaks': _streaks,
         'curtain': _curtain, 'arc': _arc, 'rays': _rays, 'water': _water, 'net': _net, 'frame': _frame}
