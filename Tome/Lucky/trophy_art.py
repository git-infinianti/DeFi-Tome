"""The picture of a trophy: what won, in a frame that is richer the rarer it was.

Everything on it follows from facts about the round, so anybody can draw it again from what is written in the asset.
The symbols are the ones of the games, from static/lucky/sprites.
"""
import hashlib
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from .games import BY_SLUG
from .games.base import CARDS, SLOTS
from .pixels import blank, mix, over, paste, put, read, rgba, write

SPRITES = Path(__file__).resolve().parent.parent / 'static' / 'lucky' / 'sprites'
SIDE, SCALE = 64, 8
EDGE = 5
# Top and bottom of the night behind it, and the colour of its light, for each game.
SKIES = {
    'lucky-lanterns': ('241038', '6b2148', 'ff9a5c'), 'night-garden': ('151040', '4c2f8c', 'ff8fb8'),
    'tide-pool': ('0d1c40', '17617a', '6fe0d0'), 'starfall': ('0c1034', '3b3f9c', 'ffe27a'),
    'wheel': ('191446', '46509e', 'fff2bd'), 'light-drop': ('10203f', '2a6a7c', '9ff5ff'),
    'scratch': ('2a1238', '8a3a6a', 'ffd36b'), 'thorns': ('0e2430', '256b54', 'a0ec84'),
    'blackjack': ('10203a', '1d5a4c', 'ffd36b'), 'video-poker': ('1c1244', '513a9a', 'ff8fb8'),
    'three-card': ('2a1030', '7c2a50', 'ffd36b'), 'baccarat': ('201030', '5c2a68', 'ffd36b'),
    'high-low': ('101a40', '2f5598', '9ff5ff'),
}
PLAIN_SKY = 'wheel'
# Edge, shade, middle, light of the frame, from the first to the rarest level.
FRAMES = (
    ('4a2418', '8a4a2c', 'c47a48', 'f0b482'), ('3a3f5c', '6c7596', 'a9b4d0', 'eef3ff'), ('7a3c10', 'c47818', 'ffc53d', 'fff2b0'),
    ('7a3c10', 'd08a1c', 'ffd35c', 'fffbe0'),
)
GEMS = ((), ('66b8fa',), ('ee4a58', '6fe0d0'), ('ff8fb8', '6fe0d0', '9a74ee', 'a0ec84'))
# What stands for a win where the game itself has no such picture.
SCRATCHED = {'sun': 'sun_drop', 'moon': 'moon_drop'}

CROWN = (
    'dd.....dd.....dd', 'drd...drrd...drd', 'dgdd.ddlgdd.ddgd', 'dlgdddlllgdddggd', 'dllgdlllgggdgggd',
    'dlllllllgggggggd', 'dgrggbgggrgbggrd', 'dlllgggggggggggd', 'dddddddddddddddd',
)
DIGITS = {
    '0': '.##.#..##..##..##..#.##.', '1': '.#..##...#...#...#..###.', '2': '.##.#..#...#..#..#..####', '3': '###....#.##....##..#.##.',
    '4': '..#..##.#.#.####..#...#.', '5': '#####...###....##..#.##.', '6': '.##.#...###.#..##..#.##.', '7': '####...#..#..#...#...#..',
    '8': '.##.#..#.##.#..##..#.##.', '9': '.##.#..##..#.###...#.##.', 'x': '........#..#.##..##.#..#',
}
RANKS = {
    'A': ('.###.', '#...#', '#...#', '#####', '#...#', '#...#', '#...#'), 'K': ('#...#', '#..#.', '#.#..', '##...', '#.#..', '#..#.', '#...#'),
    'Q': ('.###.', '#...#', '#...#', '#...#', '#.#.#', '#..#.', '.##.#'), 'J': ('..###', '...#.', '...#.', '...#.', '...#.', '#..#.', '.##..'),
    '10': ('#..##.', '#.#..#', '#.#..#', '#.#..#', '#.#..#', '#.#..#', '#..##.'), '9': ('.###.', '#...#', '#...#', '.####', '....#', '...#.', '.##..'),
    '8': ('.###.', '#...#', '#...#', '.###.', '#...#', '#...#', '.###.'), '7': ('#####', '....#', '...#.', '...#.', '..#..', '..#..', '..#..'),
    '6': ('..##.', '.#...', '#....', '####.', '#...#', '#...#', '.###.'), '5': ('#####', '#....', '####.', '....#', '....#', '#...#', '.###.'),
    '4': ('...#.', '..##.', '.#.#.', '#..#.', '#####', '...#.', '...#.'), '3': ('####.', '....#', '...#.', '..##.', '....#', '#...#', '.###.'),
    '2': ('.###.', '#...#', '....#', '...#.', '..#..', '.#...', '#####'),
}
SUITS = {
    'H': ('ee4a58', ('.##.##.', '#######', '#######', '.#####.', '..###..', '...#...')),
    'D': ('ee4a58', ('...#...', '..###..', '.#####.', '..###..', '...#...', '.......')),
    'S': ('2e2350', ('...#...', '..###..', '.#####.', '#######', '##.#.##', '..###..')),
    'C': ('2e2350', ('..###..', '..###..', '##.#.##', '#######', '##.#.##', '..###..')),
}


# ---------- What is on it ----------

def facts_of(round, result, level):
    """All that decides the picture. round has game, bet_sats and paid_sats, result is that round played again."""
    symbols, cards = _won_with(BY_SLUG[round.game], result.view)
    return {
        'game': round.game, 'level': level, 'symbols': symbols, 'cards': cards,
        'times': _times(Fraction(round.paid_sats, round.bet_sats)), 'seed': f'{round.book.commitment}:{round.number}',
    }


def _times(multiple):
    """'500x', and '87.5x' where that is not whole. Never more than it was."""
    tenths = multiple.numerator * 10 // multiple.denominator
    return f'{tenths // 10}{f".{tenths % 10}" if tenths % 10 else ""}x'


def _won_with(game, view):
    """(ids of sprites, cards), the most important first."""
    if game.kind == SLOTS:
        # Of all spins, also the free ones, the line that paid the most.
        wins = [win for spin in (view, *view['free']) for win in spin['wins']]
        names = [win['symbol'] for win in sorted(wins, key=lambda win: -win['pays'])]
        names += [symbol for symbol in game.symbols if any(symbol in column for column in view['grid'])]
        first, *others = dict.fromkeys(game.art[name] for name in names)
        # Letters are dull company.
        return [first, *(one for one in others if not one.startswith('card_'))][:3], []
    if game.kind == CARDS:
        cards = view['hands'][0]['cards'] if 'hands' in view else view.get('cards', [])
        return ['crown', 'star'], list(cards)[-5:]
    if game.slug == 'scratch':
        won = SCRATCHED.get(view['won'], view['won'])
        return [won, *(one for one in ('star', 'leaf') if one != won)], []
    return {'thorns': ['golden_light', 'leaf', 'thorn'], 'light-drop': ['light', 'lantern', 'lantern']}.get(game.slug, ['star', 'light']), []


@lru_cache(maxsize=None)
def sprite(name):
    return read((SPRITES / f'{name}.png').read_bytes())


# ---------- The picture ----------

def picture(facts, scale=SCALE):
    """The PNG of a trophy, 512 pixels wide and high."""
    return write(_paint(facts), scale)


def icon(facts):
    """The same for the asset, 32 pixels wide and high: every second pixel would lose the edges, so four are mixed."""
    whole = _paint(facts)
    return write([
        [mix(mix(whole[y][x], whole[y][x + 1], 50), mix(whole[y + 1][x], whole[y + 1][x + 1], 50), 50) for x in range(0, SIDE, 2)]
        for y in range(0, SIDE, 2)
    ])


def _paint(facts):
    level, chance = facts['level'], _Chance(facts['seed'])
    sky = SKIES.get(facts['game'], SKIES[PLAIN_SKY])
    canvas = blank(SIDE, SIDE)
    _sky(canvas, sky, level, chance)
    _ground(canvas, sky)
    if facts['cards']:
        _sparks(canvas, level, chance)
        _sprites(canvas, facts['symbols'][:1] if level > 1 else [], sky, top=5)
        _hand(canvas, facts['cards'], 23 if level > 1 else 17)
    else:
        _sprites(canvas, facts['symbols'], sky, top=10)
        _sparks(canvas, level, chance)
    _frame(canvas, level)
    _plaque(canvas, facts['times'], level)
    return canvas


class _Chance:
    """Steady numbers for the places of stars: the same facts always give the same ones."""

    def __init__(self, seed):
        self._seed, self._count = seed, 0

    def below(self, end):
        self._count += 1
        return int.from_bytes(hashlib.sha256(f'{self._seed}:{self._count}'.encode()).digest()[:4], 'big') % end


def _sky(canvas, sky, level, chance):
    top, bottom, glow = (rgba(colour) for colour in sky)
    turn = chance.below(16)
    for y in range(SIDE):
        for x in range(SIDE):
            # Steps with a checked edge between them, as in all pixel art.
            step = (y * 8 * 2 // SIDE + (x + y) % 2) // 2
            colour = mix(top, bottom, step * 14)
            dx, dy = 2 * x - SIDE + 1, 2 * y - 53
            away = dx * dx + dy * dy
            if level >= 2 and _ray(dx, dy, turn, 16 if level == 3 else 12):
                colour = mix(colour, glow, 20 if away > 1500 else 30)
            for reach, strength in ((2300, 12), (1300, 14), (600, 18)):
                if away < reach:
                    colour = mix(colour, glow, strength)
            canvas[y][x] = colour
    for _star in range(16 + 8 * level):
        x, y = EDGE + chance.below(SIDE - 2 * EDGE), EDGE + chance.below(38)
        put(canvas, x, y, rgba('ffffff', 110 + 40 * chance.below(4)))


# 16 directions in a quarter turn as whole numbers, so that no computer rounds them differently.
_SLOPES = (0, 98, 199, 303, 414, 535, 668, 821, 1000, 1219, 1497, 1871, 2414, 3297, 5027, 10153)


def _ray(dx, dy, turn, count):
    """Whether a place lies in one of the rays of light from the middle."""
    a, b, quarter = (dx, dy, 0) if dx > 0 and dy >= 0 else (dy, -dx, 1) if dy > 0 else (-dx, -dy, 2) if dx < 0 else (-dy, dx, 3)
    slope = b * 1000 // a if a else 10 ** 6
    part = quarter * 16 + sum(slope >= one for one in _SLOPES) - 1
    return (part + turn) * count * 2 // 64 % 2 == 0


def _ground(canvas, sky):
    """A round hill, on which everything stands."""
    dark, lit = mix(rgba(sky[0]), rgba('000000'), 25), mix(rgba(sky[1]), rgba(sky[2]), 30)
    for x in range(SIDE):
        top = 43 + (2 * x - SIDE + 1) ** 2 // 700
        for y in range(top, SIDE):
            canvas[y][x] = lit if y == top else mix(dark, rgba(sky[1]), 30) if y < top + 3 else dark


def _sprites(canvas, names, sky, top):
    """The one that won in front, and up to two more behind it, further away in the dark."""
    for name, left in list(zip(names[1:3], (3, 29)))[::-1]:
        dimmed = [[mix(colour, rgba(sky[1], colour[3]), 38) if colour[3] else colour for colour in row] for row in sprite(name)]
        paste(canvas, dimmed, left, top + 1)
    if names:
        front = sprite(names[0])
        around = {
            (x + dx, y + dy) for y, row in enumerate(front) for x, colour in enumerate(row) if colour[3] > 200
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        }
        for x, y in around:
            if not (0 <= x < 32 and 0 <= y < 32) or front[y][x][3] <= 200:
                put(canvas, 16 + x, top + 5 + y, rgba(sky[0], 200))
        paste(canvas, front, 16, top + 5)


def _hand(canvas, cards, top):
    """Up to five cards next to each other, each a little over the one before."""
    step = 9 if len(cards) > 4 else 11 if len(cards) > 3 else 14 if len(cards) == 3 else 17
    left = (SIDE - step * (len(cards) - 1) - 16) // 2
    for number, card in enumerate(cards):
        lift = abs(2 * number - len(cards) + 1) // 2
        _card(canvas, card, left + number * step, top + lift)


def _card(canvas, card, left, top):
    colour, suit = SUITS[card[-1]]
    for y in range(24):
        for x in range(16):
            corner = min(x, 15 - x) + min(y, 23 - y) == 0
            is_edge = x in (0, 15) or y in (0, 23)
            if not corner:
                put(canvas, left + x, top + y, rgba('5a4a86' if is_edge else 'fffaf0' if y < 16 else 'ece2f4'))
    _bits(canvas, RANKS[card[:-1]], left + 2, top + 2, colour)
    _bits(canvas, suit, left + 1, top + 10, colour)
    _bits(canvas, suit, left + 8, top + 16, colour)


def _bits(canvas, rows, left, top, colour):
    for y, row in enumerate(rows):
        for x, one in enumerate(row):
            if one == '#':
                put(canvas, left + x, top + y, rgba(colour))


def _sparks(canvas, level, chance):
    """Little stars in front of it all."""
    for number in range(2 + 3 * level):
        side = number % 2
        x, y = (EDGE + 3 + chance.below(9)) if side else (SIDE - EDGE - 4 - chance.below(9)), 8 + chance.below(36)
        arms = rgba(('ffd36b', 'ff8fb8', '6fe0d0')[number % 3] if level == 3 else 'ffd36b')
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            put(canvas, x + dx, y + dy, arms)
        put(canvas, x, y, rgba('ffffff'))


def _frame(canvas, level):
    dark, shade, base, lit = (rgba(colour) for colour in FRAMES[level])
    last = SIDE - 1
    for y in range(SIDE):
        for x in range(SIDE):
            deep = min(x, y, last - x, last - y)
            if deep >= EDGE:
                continue
            is_lit = min(x, y) < min(last - x, last - y)
            canvas[y][x] = (dark, lit if is_lit else base, base, shade if is_lit else lit, dark)[deep]
            if level and deep == 2 and (x + y) % (4 if level > 1 else 8) == 0:
                canvas[y][x] = lit if level > 1 else dark
            if level == 3 and deep == 2:
                along = x if y in (deep, last - deep) else y
                canvas[y][x] = rgba(GEMS[3][along // 6 % 4]) if along % 6 == 1 else rgba('fff8ff') if along % 6 == 2 else rgba('4a2c86')
    # Light that comes in from the frame.
    for at in range(EDGE, last - EDGE + 1):
        for x, y in ((at, EDGE), (EDGE, at)):
            canvas[y][x] = over(canvas[y][x], rgba('000000', 90))
    for x, y in ((0, 0), (last, 0), (0, last), (last, last)):
        canvas[y][x] = (0, 0, 0, 0)
    if level:
        size = 7 + (level > 1)
        for number, (left, top) in enumerate(((0, 0), (SIDE - size, 0), (0, SIDE - size), (SIDE - size, SIDE - size))):
            _corner(canvas, left, top, size, GEMS[level][number % len(GEMS[level])], (dark, shade, base, lit))
    if level == 3:
        # A crown on top of it all.
        for y, row in enumerate(CROWN):
            for x, one in enumerate(row):
                if one != '.':
                    put(canvas, (SIDE - len(row)) // 2 + x, y, rgba({'d': FRAMES[3][0], 'g': 'ffc53d', 'l': 'fff2b0', 'r': 'ee4a58', 'b': '66b8fa'}[one]))


def _corner(canvas, left, top, size, gem, colours):
    dark, shade, base, lit = colours
    for y in range(size):
        for x in range(size):
            deep = min(x, y, size - 1 - x, size - 1 - y)
            if min(x, size - 1 - x) + min(y, size - 1 - y) == 0:
                canvas[top + y][left + x] = (0, 0, 0, 0) if (left + x) % (SIDE - 1) == 0 and (top + y) % (SIDE - 1) == 0 else canvas[top + y][left + x]
                continue
            colour = dark if deep == 0 else (lit if x + y < size - 1 else shade) if deep == 1 else rgba(gem)
            canvas[top + y][left + x] = colour
    put(canvas, left + 2, top + 2, rgba('ffffff'))


def _plaque(canvas, text, level):
    """How many times the bet it paid, at the foot of the frame."""
    dark, shade, base, lit = (rgba(colour) for colour in FRAMES[level])
    wide = sum(2 if one == '.' else 5 for one in text) - 1
    left, right, top, bottom = (SIDE - wide) // 2 - 4, (SIDE - wide) // 2 + wide + 3, SIDE - 13, SIDE - 2
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            deep = min(x - left, right - x, y - top, bottom - y)
            if min(x - left, right - x) + min(y - top, bottom - y) == 0:
                continue
            canvas[y][x] = dark if deep == 0 else (lit if y == top + 1 or x == left + 1 else shade) if deep == 1 else rgba('1a1330')
    x = left + 4
    for one in text:
        if one == '.':
            put(canvas, x, top + 8, rgba('fff2b0'))
            x += 2
            continue
        rows = [DIGITS[one][at:at + 4] for at in range(0, 24, 4)]
        _bits(canvas, rows, x, top + 3, 'fff2b0')
        x += 5
