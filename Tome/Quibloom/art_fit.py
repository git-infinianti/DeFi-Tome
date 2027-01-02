"""Pixel-art fitting for wearable layers, independent of catalogue versions.

A wearable's authored anchor stays attached to the form's landmark. The occupied
extent (not transparent canvas padding) is fitted around that anchor; both its
front and rear layers use the same transform. All calculations use integers
and nearest-neighbour sampling, so there is no antialiasing or random layout.
"""

from dataclasses import dataclass
from fractions import Fraction


def _bounds(parts):
    cells = [(x, y) for rows in parts for y, row in enumerate(rows)
             for x, letter in enumerate(row) if letter != '.']
    if not cells:
        return None
    return (min(x for x, _ in cells), min(y for _, y in cells),
            max(x for x, _ in cells) + 1, max(y for _, y in cells) + 1)


def _rounded(n, d):
    """Round to a pixel edge, including negative offsets."""
    return (2 * n + d) // (2 * d)


def _axis(first, end, source_anchor, target_anchor, low, high, scale=(1, 1)):
    """Map a bounded destination axis back to source pixels.

    When the canvas is tight, shrink only the side of the anchor that is
    crowded. Keep at least a pixel on each occupied side where room exists.
    An anchor outside the sprite (e.g. a floating halo) retains its separation.
    """
    num, den = scale
    target_anchor = max(low, min(high, target_anchor))
    # Piecewise resampling around the attachment point preserves the grip,
    # centre of a hat, or wrapped part of a collar when its edges need fitting.
    pivots = [first]
    if first < source_anchor < end:
        pivots.append(source_anchor)
    pivots.append(end)
    edges = [max(low, min(high, target_anchor + _rounded((at - source_anchor) * num, den)))
             for at in pivots]
    if edges[0] == edges[-1]:
        # A whole sprite on one side of an outlying anchor (e.g. a halo)
        # should not disappear just because its preferred offset is too large.
        width = min(high - low, max(1, _rounded((end - first) * num, den)))
        if edges[0] == low:
            edges = [low, low + width]
        else:
            edges = [high - width, high]
        pivots = [first, end]
    mapped = {}
    for src0, src1, dst0, dst1 in zip(pivots, pivots[1:], edges, edges[1:]):
        size = dst1 - dst0
        for dst in range(dst0, dst1):
            if 1 < size < src1 - src0:
                # Include both edges when shrinking: one-pixel tips on a
                # mast, flag or feather are often the identifying feature.
                offset = _rounded((dst - dst0) * (src1 - src0 - 1), size - 1)
            else:
                offset = ((2 * (dst - dst0) + 1) * (src1 - src0)) // (2 * size)
            mapped[dst] = src0 + offset
    return mapped


def _interpolate(value, before, after):
    """Piecewise mapping between pixel edges; beyond the landmarks translate."""
    if value <= before[0]:
        return after[0] + value - before[0]
    if value >= before[-1]:
        return after[-1] + value - before[-1]
    for a, b, c, d in zip(before, before[1:], after, after[1:]):
        if a <= value < b:
            return c + _rounded((value - a) * (d - c), b - a)
    raise AssertionError('Missing landmark segment')


def _face_axis(first, end, column, shape, body_x, canvas):
    # The original accessories were drawn around the common face: 4-cell
    # eyes at x=6 and 14, around the anchor at x=12. Match the *edges* of
    # both eyes, rather than uniformly squeezing the space occupied by lenses.
    (left, _), (right, _) = shape['face'][:2]
    wide = 5 if shape['open_eyes'] == 'wide' else 4
    original = [column - 6, column - 2, column + 2, column + 6]
    actual = [body_x + left, body_x + left + wide,
              body_x + right, body_x + right + wide]
    target_first = _interpolate(first, original, actual)
    target_end = _interpolate(end, original, actual)
    if target_first < 0 or target_end > canvas:
        # Preserve all painted pixels even for a full-width mask with a
        # wide-eyed form; the normal anchor still keeps it centred.
        return _axis(first, end, column, body_x + shape['eyes'][0], 0, canvas)
    # Sample at pixel centres, in doubled coordinates, so expansion/contraction
    # of each lens preserves its alignment with the animated eye.
    return {x: _interpolate(2 * x + 1, [2 * a for a in actual], [2 * a for a in original]) // 2
            for x in range(target_first, target_end)}


@dataclass(frozen=True)
class Placement:
    parts: dict
    xs: dict
    ys: dict
    ys_by_x: dict | None = None

    def pixels(self, part):
        rows = self.parts.get(part, ())
        for x, sx in self.xs.items():
            ys = self.ys_by_x.get(x, self.ys) if self.ys_by_x else self.ys
            for y, sy in ys.items():
                if 0 <= sy < len(rows) and 0 <= sx < len(rows[sy]) and rows[sy][sx] != '.':
                    yield x, y, rows[sy][sx]


def place(thing, slot, form, shape, canvas, body_x, body_y, mouth_height, stretch_rows, *, outfit=()):
    """One shared, deterministic fit for both wearable grids on a given form."""
    parts = {part: thing[part] for part in ('grid', 'behind') if thing.get(part)}
    if not parts:
        return Placement({}, {}, {})
    column, line = thing['anchor']
    if thing.get('stretch'):
        width = shape['head_width' if slot == 'hat' else 'neck_width'] + thing.get('spare', 0)
        # Don't remove the central motif when a tiny form wears an oversized
        # collar. Remaining compression is handled by anchored resampling.
        left, right = thing['stretch']
        original_width = len(next(iter(parts.values()))[0])
        width = max(width, original_width - max(0, right - left - 1))
        parts = {part: stretch_rows(rows, thing['stretch'], width)[0] for part, rows in parts.items()}
        column += (width - original_width) // 2
    bounds = _bounds(parts.values())
    if not bounds:
        return Placement(parts, {}, {})
    x0, y0, x1, y1 = bounds
    anchor = {'hat': 'head', 'face': 'eyes', 'neck': 'neck', 'held': 'held', 'back': 'back'}[slot]
    x, y = shape[anchor]
    dx, dy = thing.get('shift', {}).get(form, [0, 0])
    x += body_x + dx
    y += body_y + dy
    left, right, top, bottom = 0, canvas, 0, canvas
    scale_x = scale_y = (1, 1)
    (_, eye_top), (right_eye, _) = shape['face'][:2]
    mouth = shape['face'][2][1] + body_y
    eye_top += body_y

    if slot == 'hat':
        if not thing.get('stretch'):
            # Head widths are authored per form. Brims remain a little larger
            # than the head instead of turning into a narrow strip.
            scale_x = (max(9, min(12, shape['head_width'])), 10)
        # A brim/crown sits above the eyes. Wraparound objects such as
        # headphones and transparent helmets have an anchor well inside
        # their grid; those intentionally extend down beside the face.
        if line >= y1 - 2:
            bottom = eye_top
            y = min(y, bottom - 1)
            # A large headpiece must read as an accessory rather than an
            # enormous second body. A brim may be substantially wider than
            # the crown; when paired with wings/held objects it gets a
            # little more breathing room on the sides.
            width, height = x1 - x0, y1 - y0
            if width >= 20 or height >= 13:
                width_limit = max(15, shape['head_width'] + 8 - bool({'held', 'back'} & set(outfit)))
                height_limit = 12
                factor = min((width_limit, width), (height_limit, height), (1, 1),
                             key=lambda ratio: Fraction(*ratio))
                scale_x = scale_y = factor
    elif slot == 'face':
        if line < 0:
            # Cheek stickers and moustaches should follow the cheeks/mouth,
            # not a fixed number of rows after the eye on every evolution.
            if y1 - y0 <= 3:
                y += shape['face'][3][1] - shape['eyes'][1] - 4
            else:
                y += mouth - body_y - shape['eyes'][1] - 3
    elif slot == 'neck':
        # Keep the animated mouth free. A low, round baby needs the collar
        # folded a little shorter rather than spilling through the cheeks
        # or past the bottom of the canvas.
        # The neckline can meet the last mouth row: the face is drawn
        # above it, so this does not cover the mouth in any animation.
        # Keep pendants on the chest rather than floating under the feet.
        top = max(0, mouth - min(3, max(1, line)))
        body_bottom = body_y + max(i for i, row in enumerate(shape['rows']) if row.strip('.')) + 1
        bottom = min(canvas, max(mouth + mouth_height + 1, body_bottom + 1))
        y = max(y, min(bottom - 1, mouth + mouth_height - 1))
        if not thing.get('stretch'):
            width = max(10, min(18, shape['neck_width']))
            # Imported/external traits can contain two front accessories
            # even though this site's draw excludes them. Let the collar
            # show beyond a broad beard or mask rather than disappear.
            if 'face' in outfit:
                width = min(21, width + 4)
            scale_x = (width, 14)
    elif slot == 'held':
        # The hand/side anchor remains fixed and the item fits beside the
        # face, not on top of the eyes. Wide objects get a narrower side
        # before their pixels are simply cut off at the right canvas edge.
        right_eye_width = 5 if shape['open_eyes'] == 'wide' else 4
        side_row = max(0, min(len(shape['rows']) - 1, y - body_y))
        side = shape['rows'][side_row].rstrip('.')
        if side:
            x = min(x, body_x + len(side))
        left = min(x, body_x + right_eye + right_eye_width)
        if 'hat' in outfit and line - y0 > 12:
            # The tall end of a staff or balloon should not run through
            # a hat. Keep the grip in place and shorten only the tall
            # section above it.
            top = max(0, eye_top - 7)
    elif slot == 'back':
        width = x1 - x0
        body_width = max(len(row.rstrip('.')) - (len(row) - len(row.lstrip('.')))
                         for row in shape['rows'] if row.strip('.'))
        frontage = 0
        if isinstance(outfit, dict):
            for front in ('hat', 'face'):
                thing_in_front = outfit.get(front)
                if thing_in_front:
                    front_bounds = _bounds([thing_in_front['grid']])
                    if front_bounds:
                        frontage = max(frontage, front_bounds[2] - front_bounds[0])
        # Keep the edges of wings visible around broad helmets and masks.
        target_width = min(canvas, max(24, body_width + 6, frontage + 4))
        if width > target_width:
            scale_x = scale_y = (target_width, width)

    xs = (_face_axis(x0, x1, column, shape, body_x, canvas) if slot == 'face' and not dx
          else _axis(x0, x1, column, x, left, right, scale_x))
    ys = _axis(y0, y1, line, y, top, bottom, scale_y)
    ys_by_x = None
    if slot == 'neck':
        # High collar points and scarf tails may rise to the sides of the
        # cheeks. Only their centre is kept below the animated mouth. Fit
        # these columns individually, tapering the constraint toward the
        # sides, instead of flattening the whole collar into a short stripe.
        mouth_x = body_x + shape['face'][2][0]
        ys_by_x = {}
        for dest, src in xs.items():
            distance = max(mouth_x - dest, dest - (mouth_x + 3), 0)
            limit = max(top, mouth + mouth_height - 1 - distance)
            if limit <= top:
                continue
            painted = [sy for rows in parts.values() for sy, row in enumerate(rows)
                       if 0 <= src < len(row) and row[src] != '.']
            if painted:
                first, end = min(painted), max(painted) + 1
                if any(sy in painted for py, sy in ys.items() if py < limit):
                    ys_by_x[dest] = _axis(first, end, line, max(y, limit + 1), limit, bottom)
    return Placement(parts, xs, ys, ys_by_x)
