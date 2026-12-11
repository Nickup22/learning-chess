"""Profile pictures, treated as untrusted input.

The browser crops the chosen picture to a square and sends it as a small PNG. The server never stores or
serves those bytes: it decodes the PNG itself (8-bit RGB or RGBA, not interlaced, SIZE_MIN..SIZE_MAX pixels
a side, every chunk's checksum checked, decompression capped at the exact size the header promises) and
writes a fresh PNG from the pixels alone. Anything else in the file (text, metadata, colour profiles,
extra chunks, data after the end) is dropped, and anything that is not such a PNG (SVG, HTML, GIF, a
JPEG renamed .png, a zip bomb) is refused. Pure standard library, like the rest of the server.
"""

from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SIZE_MIN = 16
SIZE_MAX = 256
MAX_UPLOAD = 256 * 1024            # bytes of the uploaded file
CHANNELS = {2: 3, 6: 4}            # PNG colour type -> bytes per pixel at 8 bits (RGB, RGBA)


class AvatarError(ValueError):
    pass


def _chunks(data: bytes):
    if not data.startswith(PNG_SIGNATURE):
        raise AvatarError("not a PNG")
    pos = len(PNG_SIGNATURE)
    while True:
        if pos + 8 > len(data):
            raise AvatarError("truncated")
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 8 + length + 4
        if length > len(data) or end > len(data):
            raise AvatarError("truncated")
        body = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[end - 4:end])
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise AvatarError("bad checksum")
        yield kind, body
        if kind == b"IEND":
            return
        pos = end


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(raw: bytes, width: int, height: int, bpp: int) -> list[bytearray]:
    stride = width * bpp
    rows: list[bytearray] = []
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        kind = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if kind == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif kind == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                up_left = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(left, prev[i], up_left)) & 0xFF
        elif kind != 0:
            raise AvatarError("bad filter")
        rows.append(line)
        prev = line
    return rows


def decode(data: bytes) -> tuple[int, int, int, list[bytearray]]:
    """(width, height, colour type, pixel rows) of a PNG we accept; AvatarError otherwise."""
    if len(data) > MAX_UPLOAD:
        raise AvatarError("too big")
    header = None
    idat = []
    for kind, body in _chunks(data):
        if header is None:
            if kind != b"IHDR" or len(body) != 13:
                raise AvatarError("no header")
            width, height, depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
            if not (SIZE_MIN <= width <= SIZE_MAX and SIZE_MIN <= height <= SIZE_MAX):
                raise AvatarError("bad size")
            if depth != 8 or ctype not in CHANNELS or comp or filt or interlace:
                raise AvatarError("unsupported format")
            header = (width, height, ctype)
        elif kind == b"IDAT":
            idat.append(body)
    if header is None or not idat:
        raise AvatarError("no image data")
    width, height, ctype = header
    bpp = CHANNELS[ctype]
    expected = height * (1 + width * bpp)
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(b"".join(idat), expected)
    except zlib.error:
        raise AvatarError("bad image data") from None
    if len(raw) != expected or inflater.unconsumed_tail or not inflater.eof:
        raise AvatarError("bad image data")
    return width, height, ctype, _unfilter(raw, width, height, bpp)


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def encode(width: int, height: int, ctype: int, rows: list[bytearray]) -> bytes:
    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    return (PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, ctype, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b""))


def clean(data: bytes) -> bytes:
    """The uploaded PNG redrawn from its pixels alone."""
    return encode(*decode(data))


# A transparent 1x1 picture, served for accounts without one so the letter avatar stays visible.
EMPTY = encode(1, 1, 6, [bytearray(4)])
