"""Avatars: the PNG check and redraw, and the upload and serving endpoints."""

import struct
import unittest
import zlib

from chesslab.server import avatars
from chesslab.server.app import AVATAR_UPLOADS_PER_HOUR
from tests.helpers import http
from tests.test_server import ServerTestCase


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def ihdr(w, h, depth=8, ctype=6, interlace=0) -> bytes:
    return chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, interlace))


def filtered(rows, bpp, kinds):
    """Rows encoded with the given PNG filter per row, the way other encoders write them."""
    out, prev = b"", bytearray(len(rows[0]))
    for row, kind in zip(rows, kinds):
        line = bytearray(len(row))
        for i, x in enumerate(row):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            pred = [0, a, b, (a + b) >> 1, avatars._paeth(a, b, c)][kind]
            line[i] = (x - pred) & 0xFF
        out += bytes([kind]) + bytes(line)
        prev = row
    return out


def picture(w=20, h=20, ctype=6):
    bpp = avatars.CHANNELS[ctype]
    return [bytearray((x * 13 + y * 7 + x * y) % 256 for x in range(w * bpp)) for y in range(h)]


def png(rows, w, h, ctype=6, kinds=None, extra=b"", tail=b""):
    bpp = avatars.CHANNELS[ctype]
    raw = filtered(rows, bpp, kinds or [0] * h)
    return (avatars.PNG_SIGNATURE + ihdr(w, h, ctype=ctype) + extra + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"") + tail)


class DecodeTest(unittest.TestCase):
    def test_every_filter_decodes(self):
        for ctype in (2, 6):
            rows = picture(ctype=ctype)
            data = png(rows, 20, 20, ctype, kinds=[i % 5 for i in range(20)])
            w, h, t, out = avatars.decode(data)
            self.assertEqual((w, h, t), (20, 20, ctype))
            self.assertEqual(out, rows)

    def test_redraw_drops_everything_but_the_pixels(self):
        rows = picture()
        dirty = png(rows, 20, 20, extra=chunk(b"tEXt", b"Comment\x00<script>alert(1)</script>"),
                    tail=b"<html>after the end</html>")
        clean = avatars.clean(dirty)
        self.assertNotIn(b"tEXt", clean)
        self.assertNotIn(b"script", clean)
        self.assertNotIn(b"html", clean)
        self.assertEqual(avatars.decode(clean)[3], rows)
        self.assertEqual(avatars.clean(clean), clean)

    def test_refuses_what_is_not_a_plain_png(self):
        rows = picture()
        good = png(rows, 20, 20)
        bad = {
            "svg": b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "gif": b"GIF89a" + b"\x00" * 100,
            "jpeg": b"\xff\xd8\xff\xe0" + b"\x00" * 100,
            "truncated": good[:60],
            "bad checksum": good[:-20] + bytes([good[-20] ^ 1]) + good[-19:],
            "tiny": png(picture(8, 8), 8, 8),
            "huge": avatars.PNG_SIGNATURE + ihdr(5000, 5000) + chunk(b"IEND", b""),
            "16 bit": avatars.PNG_SIGNATURE + ihdr(20, 20, depth=16) + chunk(b"IEND", b""),
            "palette": avatars.PNG_SIGNATURE + ihdr(20, 20, ctype=3) + chunk(b"IEND", b""),
            "interlaced": avatars.PNG_SIGNATURE + ihdr(20, 20, interlace=1) + chunk(b"IEND", b""),
            "no data": avatars.PNG_SIGNATURE + ihdr(20, 20) + chunk(b"IEND", b""),
            "bad filter": avatars.PNG_SIGNATURE + ihdr(20, 20) + chunk(b"IDAT", zlib.compress(b"\x09" * (20 * 81)))
            + chunk(b"IEND", b""),
            # a small file that inflates far past what the header promises
            "bomb": avatars.PNG_SIGNATURE + ihdr(20, 20) + chunk(b"IDAT", zlib.compress(b"\x00" * 10_000_000, 9))
            + chunk(b"IEND", b""),
            "too short": avatars.PNG_SIGNATURE + ihdr(20, 20) + chunk(b"IDAT", zlib.compress(b"\x00" * 100))
            + chunk(b"IEND", b""),
            "too big upload": good + b"\x00" * avatars.MAX_UPLOAD,
        }
        for name, data in bad.items():
            with self.subTest(name):
                with self.assertRaises(avatars.AvatarError):
                    avatars.clean(data)

    def test_empty_placeholder_is_valid(self):
        self.assertTrue(avatars.EMPTY.startswith(avatars.PNG_SIGNATURE))
        self.assertTrue(avatars.EMPTY.endswith(chunk(b"IEND", b"")))


class AvatarServerTest(ServerTestCase):
    async def upload(self, token, body, ctype="image/png"):
        return await http(self.port, "POST", "/api/account/avatar", raw=body, token=token,
                          headers={"Content-Type": ctype})

    async def test_upload_serve_and_remove(self):
        admin, _ = await self.register("boss")
        token, _ = await self.register("alice")
        await self.register("bob")
        rows = picture(32, 32)
        res = await self.upload(token, png(rows, 32, 32, extra=chunk(b"tEXt", b"x\x00y")))
        self.assertEqual(res.status, 200, res.text)
        self.assertTrue(res.json()["avatar"])
        me = (await http(self.port, "GET", "/api/me", token=token)).json()["user"]
        self.assertEqual(me["avatar"], res.json()["avatar"])
        self.assertTrue((await http(self.port, "GET", "/api/users/alice")).json()["avatar"])

        pic = await http(self.port, "GET", "/api/users/alice/avatar")
        self.assertEqual(pic.status, 200)
        self.assertEqual(pic.header("content-type"), "image/png")
        self.assertEqual(pic.header("x-content-type-options"), "nosniff")
        self.assertIn("sandbox", pic.header("content-security-policy"))
        self.assertNotIn(b"tEXt", pic.body)
        self.assertEqual(avatars.decode(pic.body)[3], rows)

        for name in ("bob", "nobody"):
            self.assertEqual((await http(self.port, "GET", f"/api/users/{name}/avatar")).body, avatars.EMPTY)
        self.assertIsNone((await http(self.port, "GET", "/api/users/bob")).json()["avatar"])

        res = await http(self.port, "DELETE", "/api/admin/users/alice/avatar", token=token)
        self.assertEqual(res.status, 403)
        res = await http(self.port, "DELETE", "/api/admin/users/alice/avatar", token=admin)
        self.assertEqual(res.status, 200)
        self.assertEqual((await http(self.port, "GET", "/api/users/alice/avatar")).body, avatars.EMPTY)

        await self.upload(token, png(rows, 32, 32))
        res = await http(self.port, "DELETE", "/api/account/avatar", token=token)
        self.assertIsNone(res.json()["avatar"])

    async def test_refuses_other_files(self):
        token, _ = await self.register("alice")
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
        self.assertEqual((await self.upload(token, svg, "image/svg+xml")).status, 415)
        self.assertEqual((await self.upload(token, svg)).status, 400)
        self.assertEqual((await self.upload(token, b"x" * (avatars.MAX_UPLOAD + 1))).status, 413)
        self.assertEqual((await self.upload(None, png(picture(), 20, 20))).status, 401)
        self.assertEqual((await http(self.port, "GET", "/api/users/alice/avatar")).body, avatars.EMPTY)

    async def test_upload_limit(self):
        token, _ = await self.register("alice")
        data = png(picture(), 20, 20)
        for _ in range(AVATAR_UPLOADS_PER_HOUR):
            self.assertEqual((await self.upload(token, data)).status, 200)
        self.assertEqual((await self.upload(token, data)).status, 429)

    async def test_disabled_accounts_show_no_picture(self):
        admin, _ = await self.register("boss")
        token, _ = await self.register("alice")
        await self.upload(token, png(picture(), 20, 20))
        await http(self.port, "POST", "/api/admin/users/alice", {"disabled": True}, token=admin)
        self.assertEqual((await http(self.port, "GET", "/api/users/alice/avatar")).body, avatars.EMPTY)


if __name__ == "__main__":
    unittest.main()
