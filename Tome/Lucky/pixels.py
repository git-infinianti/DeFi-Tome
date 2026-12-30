"""Small pictures as rows of pixels, read from and written to PNG without any extra package.

A picture is a list of rows, and a pixel is (red, green, blue, alpha). The same pixels always give the same bytes.
"""
import struct
import zlib

CLEAR = (0, 0, 0, 0)
_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def blank(width, height, colour=CLEAR):
    return [[colour] * width for _row in range(height)]


def rgba(text, alpha=255):
    """'ffd36b' as a pixel."""
    return tuple(int(text[at:at + 2], 16) for at in (0, 2, 4)) + (alpha,)


def over(below, above):
    """One pixel laid over another."""
    if above[3] == 255 or not below[3]:
        return above
    if not above[3]:
        return below
    left = below[3] * (255 - above[3]) // 255
    total = above[3] + left
    return tuple((above[i] * above[3] + below[i] * left) // total for i in range(3)) + (total,)


def mix(a, b, percent):
    """From a (0) to b (100), in whole numbers so that every computer agrees."""
    return tuple((a[i] * (100 - percent) + b[i] * percent + 50) // 100 for i in range(4))


def paste(picture, stamp, left, top, scale=1):
    """Lay a picture over another, every pixel of it scale times as big."""
    for y, row in enumerate(stamp):
        for x, colour in enumerate(row):
            if colour[3]:
                for dy in range(scale):
                    for dx in range(scale):
                        put(picture, left + x * scale + dx, top + y * scale + dy, colour)


def put(picture, x, y, colour):
    if 0 <= y < len(picture) and 0 <= x < len(picture[0]):
        picture[y][x] = over(picture[y][x], colour)


def write(picture, scale=1):
    """The PNG of a picture."""
    lines = b''.join((b'\0' + b''.join(bytes(colour) * scale for colour in row)) * scale for row in picture)
    size = struct.pack('>IIBBBBB', len(picture[0]) * scale, len(picture) * scale, 8, 6, 0, 0, 0)
    return _SIGNATURE + _chunk(b'IHDR', size) + _chunk(b'IDAT', zlib.compress(lines, 9)) + _chunk(b'IEND', b'')


def _chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def read(data):
    """The pixels of a PNG as write() and Quibloom make it. Other kinds of PNG are refused."""
    if data[:8] != _SIGNATURE:
        raise ValueError('not a PNG')
    at, packed, size = 8, b'', None
    while at < len(data):
        length, kind = struct.unpack('>I4s', data[at:at + 8])
        body = data[at + 8:at + 8 + length]
        if kind == b'IHDR':
            size = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            packed += body
        at += length + 12
    if size is None or size[2:] != (8, 6, 0, 0, 0):
        raise ValueError('not a PNG that this site made')
    lines, width, rows = zlib.decompress(packed), size[0], []
    for start in range(0, size[1] * (width * 4 + 1), width * 4 + 1):
        if lines[start]:
            raise ValueError('not a PNG that this site made')
        rows.append([tuple(lines[start + 1 + x * 4:start + 5 + x * 4]) for x in range(width)])
    return rows
