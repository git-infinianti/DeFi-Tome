"""New, deterministic markings for the second Quibloom art catalogue.

Coordinates follow the original body pattern renderer: i/k are distances from
row edges, j is height in cells, u spans -100..100 and v spans 0..100.
Return None for an unmarked cell, or a palette index (including zero).
"""
SHAPES = frozenset((
    'pinstripes', 'muzzle_bib', 'tiptoe', 'saddle', 'dashes', 'temple',
    'chevrons', 'arrowhead', 'collar_line', 'herringbone', 'seedpods',
    'quartered', 'diamond_lattice', 'ripples', 'pebbles', 'fan_feathers', 'braid',
    'daisy_chain', 'snowflakes', 'lightning_forks', 'honeycomb', 'moon_phases',
    'tapestry', 'compass', 'tessellation',
))


def pattern(shape, i, x, j, u, v, k):
    side = min(i, k)
    if shape == 'pinstripes':
        return 0 if (x - j // 4) % 4 == 1 and v > 20 else None
    if shape == 'muzzle_bib':
        return 0 if abs(u) < 65 - abs(v - 85) and v > 60 else None
    if shape == 'tiptoe':
        return 0 if v >= 86 or (v > 65 and side < 2) else None
    if shape == 'saddle':
        return 0 if 18 < v < 48 and (abs(u) > 48 or v < 24) else None
    if shape == 'dashes':
        a, b = (x + 3 * (j // 5)) % 7, j % 5
        return 0 if (a, b) in ((1, 0), (1, 1), (4, 3), (5, 3)) else None
    if shape == 'temple':
        return 0 if (v < 40 and 25 < abs(u) < 55) or (v < 15 and abs(u) < 18) else None
    if shape == 'chevrons':
        line = (j + abs(x - 12) // 2) % 6
        return 0 if line == 1 else 1 if line == 2 else None
    if shape == 'arrowhead':
        return 0 if 20 < v < 80 and 62 < abs(u) + abs(v - 55) < 87 else None
    if shape == 'collar_line':
        return 0 if 21 < v + u * u // 800 < 32 else None
    if shape == 'herringbone':
        a = (x + j if (x // 4) % 2 == 0 else x - j) % 5
        return 0 if a == 0 else None
    if shape == 'seedpods':
        a, b = (x + 3 * (j // 6)) % 6, j % 6
        return 1 if (a, b) == (2, 2) else 0 if (a, b) in ((2, 1), (3, 2), (2, 3), (1, 2), (1, 1)) else None
    if shape == 'quartered':
        return (0 if v < 50 else 1) if (u < 0) == (v < 50) else None
    if shape == 'diamond_lattice':
        a, b = (x + j) % 6, (x - j) % 6
        return 1 if a == b == 0 else 0 if a == 0 or b == 0 else None
    if shape == 'ripples':
        a, b = x % 10 - 4, j % 8 - 4
        r = a * a + b * b
        return 0 if 10 <= r <= 15 else 1 if 22 <= r <= 29 else None
    if shape == 'pebbles':
        # Deliberately irregular mosaic of differently sized stones.
        row, col = divmod(j, 4)[0], (x + (j // 4 % 2) * 3) % 6
        a, b = col, j % 4
        return (0 if (row + x // 6) % 3 else 1) if (a in (1, 2, 3) and b in (1, 2)) or (a == 2 and b == 0) else None
    if shape == 'fan_feathers':
        a, b = (x + (j // 5 % 2) * 3) % 7 - 3, j % 5
        return 2 if a == 0 and b == 0 else 1 if abs(a) == b - 1 else 0 if abs(a) < b - 1 else None
    if shape == 'braid':
        a, b = x % 8, j % 6
        return 0 if (a + b) % 8 in (0, 1) else 1 if (a - b + 3) % 8 in (0, 1) else None
    if shape == 'daisy_chain':
        a, b = (x + 3 * (j // 7)) % 7 - 3, j % 7 - 3
        return 0 if abs(a) + abs(b) <= 1 else 1 if abs(a) + abs(b) == 2 or (abs(a) == abs(b) == 2) else None
    if shape == 'snowflakes':
        a, b = (x + 4 * (j // 8)) % 8 - 3, j % 8 - 3
        return 1 if a == b == 0 else 0 if (a == 0 or b == 0 or abs(a) == abs(b)) and max(abs(a), abs(b)) < 3 else None
    if shape == 'lightning_forks':
        a, b = (x + 3 * (j // 7)) % 7, j % 7
        return 1 if (a, b) in ((3, 2), (2, 4)) else 0 if (a, b) in ((4, 0), (3, 1), (2, 2), (4, 2), (3, 3), (1, 5), (0, 6)) else None
    if shape == 'honeycomb':
        a, b = (x + 3 * (j // 4)) % 6, j % 4
        return 1 if (b == 0 and a in (2, 3)) or (b == 3 and a in (1, 4)) else 0 if (b in (1, 2) and a in (0, 5)) else None
    if shape == 'moon_phases':
        a, b = (x + (j // 6 % 2) * 3) % 7 - 3, j % 6 - 2
        if a*a+b*b <= 5 and ((a-2)*(a-2)+b*b > 5 or (j // 6) % 2):
            return 0 if abs(a)+abs(b) < 3 else 1
        return None
    if shape == 'tapestry':
        a, b = x % 8 - 3, j % 8 - 3
        if a == b == 0:
            return 1
        if abs(a)+abs(b) <= 3:
            return 2 if a == 0 or b == 0 else 3
        return 0 if (a+b) % 4 == 0 else None
    if shape == 'compass':
        a, b = x % 9 - 4, j % 9 - 4
        if a == b == 0:
            return 0
        if (a == 0 or b == 0) and max(abs(a), abs(b)) <= 3:
            return 1
        if abs(a) == abs(b) and abs(a) <= 2:
            return 2
        return 0 if 10 <= a*a+b*b <= 12 else None
    if shape == 'tessellation':
        a, b = (x + (j // 5 % 2)*3) % 6, j % 5
        if (a + b) % 5 == 0 or b == 0:
            return 0
        return 1 + ((x // 6 + j // 5 + (a > b)) % 3)
    return None
