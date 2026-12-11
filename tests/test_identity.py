"""Telling visitors apart behind a tunnel: the PROXY protocol header and the signed device cookie."""

import asyncio
import os
import sqlite3
import struct
import tempfile
import unittest

from chesslab.net import proxy
from chesslab.net.http import HttpServer, Response, Router
from chesslab.server.app import LOGINS_PER_CLIENT, MAX_SOCKETS_PER_IP, REGISTRATIONS_PER_DEVICE
from chesslab.server.db import MIGRATIONS, Database
from chesslab.server.identity import DEVICE_COOKIE, DeviceIds, SlidingLimit, client_key
from tests.helpers import http
from tests.test_server import ServerTestCase


def v2_header(src: str, dst: str = "127.0.0.1", command: int = 1) -> bytes:
    import ipaddress
    a, b = ipaddress.ip_address(src), ipaddress.ip_address(dst)
    if a.version == 4:
        payload = a.packed + b.packed + struct.pack("!HH", 51000, 443)
        family = 0x11
    else:
        payload = a.packed + b.packed + struct.pack("!HH", 51000, 443)
        family = 0x21
    return proxy.V2_SIGNATURE + bytes([0x20 | command, family]) + struct.pack("!H", len(payload)) + payload


class ParseTest(unittest.TestCase):
    def test_v1(self):
        self.assertEqual(proxy.parse_v1(b"PROXY TCP4 203.0.113.9 10.0.0.1 51000 443\r\n"), "203.0.113.9")
        self.assertEqual(proxy.parse_v1(b"PROXY TCP6 2001:db8::5 ::1 51000 443\r\n"), "2001:db8::5")
        self.assertIsNone(proxy.parse_v1(b"PROXY UNKNOWN\r\n"))
        for bad in (b"PROXY TCP4 nonsense 10.0.0.1 1 2\r\n", b"PROXY TCP4 2001:db8::5 ::1 1 2\r\n",
                    b"PROXY TCP4 1.2.3.4 5.6.7.8 1 99999\r\n", b"PROXY TCP4 1.2.3.4\r\n",
                    b"PROXY TCP4 1.2.3.4 5.6.7.8 1 2\n", b"PROXY TCP4 1.2.3.4 5.6.7.8 1 2 " + b"x" * 120 + b"\r\n"):
            with self.subTest(line=bad):
                with self.assertRaises(proxy.ProxyHeaderError):
                    proxy.parse_v1(bad)

    def test_v2(self):
        head = v2_header("198.51.100.4")
        self.assertEqual(proxy.parse_v2(head[:16], head[16:]), "198.51.100.4")
        head = v2_header("2001:db8::7", "::1")
        self.assertEqual(proxy.parse_v2(head[:16], head[16:]), "2001:db8::7")
        local = v2_header("198.51.100.4", command=0)
        self.assertIsNone(proxy.parse_v2(local[:16], local[16:]))
        with self.assertRaises(proxy.ProxyHeaderError):
            proxy.parse_v2(b"x" * 16, b"")


class ProxyServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        router = Router()

        async def whoami(req):
            return Response(req.remote)
        router.add("GET", "/who", whoami)
        self.trusted = True
        self.server = HttpServer(router, proxy_protocol=True, proxy_trusted=lambda remote: self.trusted)
        await self.server.start("127.0.0.1", 0)

    async def asyncTearDown(self):
        await self.server.close()

    async def raw(self, data: bytes) -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.server.port)
        writer.write(data)
        await writer.drain()
        out = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        return out

    REQUEST = b"GET /who HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"

    async def test_v1_header_gives_the_visitor_address(self):
        out = await self.raw(b"PROXY TCP4 203.0.113.9 127.0.0.1 51000 8080\r\n" + self.REQUEST)
        self.assertTrue(out.endswith(b"203.0.113.9"), out)

    async def test_v2_header_gives_the_visitor_address(self):
        out = await self.raw(v2_header("198.51.100.4") + self.REQUEST)
        self.assertTrue(out.endswith(b"198.51.100.4"), out)

    async def test_no_header_keeps_the_peer(self):
        # a health check from this machine sends no header
        out = await self.raw(self.REQUEST)
        self.assertTrue(out.endswith(b"127.0.0.1"), out)
        for method in (b"POST", b"PUT /", b"PATCH"):   # starts like "PROXY " but is not one
            out = await self.raw(method + b" /who HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            self.assertIn(b"HTTP/1.1", out)

    async def test_header_from_untrusted_peer_is_refused(self):
        self.trusted = False
        self.assertEqual(await self.raw(b"PROXY TCP4 203.0.113.9 127.0.0.1 51000 8080\r\n" + self.REQUEST), b"")
        out = await self.raw(self.REQUEST)            # without a header the request is served
        self.assertTrue(out.endswith(b"127.0.0.1"), out)

    async def test_broken_header_closes_the_connection(self):
        self.assertEqual(await self.raw(b"PROXY TCP4 not-an-address\r\n" + self.REQUEST), b"")

    async def test_off_by_default(self):
        plain = HttpServer(self.server.router)
        await plain.start("127.0.0.1", 0)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", plain.port)
            writer.write(b"PROXY TCP4 203.0.113.9 127.0.0.1 51000 8080\r\n" + self.REQUEST)
            out = await asyncio.wait_for(reader.read(), 10)
            writer.close()
            self.assertIn(b"400", out.split(b"\r\n")[0])
        finally:
            await plain.close()


class DeviceIdTest(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")

    def test_signed_and_stable_across_restarts(self):
        devices = DeviceIds(self.db)
        device_id, value = devices.new()
        self.assertEqual(devices.verify(value), device_id)
        self.assertEqual(DeviceIds(self.db).verify(value), device_id)     # the key is kept in the database
        self.assertIsNone(devices.verify(device_id + ".AAAAAAAAAAAAAAAAAAAAAA"))
        self.assertIsNone(devices.verify("x" * 100))
        self.assertIsNone(devices.verify(None))
        other = DeviceIds(Database(":memory:"))
        self.assertIsNone(other.verify(value))                             # another server's cookie

    def test_client_key(self):
        self.assertEqual(client_key("127.0.0.1", "abc"), "device:abc")
        self.assertEqual(client_key("203.0.113.9", None), "ip:203.0.113.9")
        self.assertEqual(client_key("127.0.0.1", None), "anonymous")
        self.assertEqual(client_key("::1", None), "anonymous")

    def test_sliding_limit(self):
        limit = SlidingLimit(2, 60)
        self.assertTrue(limit.allow("a", now=0))
        self.assertTrue(limit.allow("a", now=1))
        self.assertFalse(limit.allow("a", now=2))
        self.assertTrue(limit.allow("b", now=2))
        self.assertTrue(limit.allow("a", now=61))


class MigrationTest(unittest.TestCase):
    def test_existing_database_gets_the_new_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.sqlite3")
            conn = sqlite3.connect(path, isolation_level=None)
            for i, sql in enumerate(MIGRATIONS[:5], start=1):
                for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {i}")
            conn.execute("INSERT INTO events (ts, kind) VALUES (1, 'login')")
            conn.close()
            db = Database(path)
            self.assertEqual(db.conn.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertIsNone(db.events()[0]["device"])
            db.add_event("login", 1, "a", device="dev1")
            self.assertEqual(db.events()[0]["device"], "dev1")
            db.close()


class DeviceCookieServerTest(ServerTestCase):
    async def device_cookie(self) -> str:
        res = await http(self.port, "GET", "/")
        cookie = next(c for c in res.headers["set-cookie"] if c.startswith(DEVICE_COOKIE + "="))
        self.assertIn("HttpOnly", cookie)
        return cookie.split(";")[0]

    async def test_page_gives_a_device_cookie_once(self):
        cookie = await self.device_cookie()
        res = await http(self.port, "GET", "/", headers={"Cookie": cookie})
        self.assertFalse(any(c.startswith(DEVICE_COOKIE) for c in res.headers.get("set-cookie", [])))
        res = await http(self.port, "GET", "/", headers={"Cookie": DEVICE_COOKIE + "=forged.value"})
        self.assertTrue(any(c.startswith(DEVICE_COOKIE) for c in res.headers.get("set-cookie", [])))

    async def test_login_limit_is_per_device(self):
        await self.register("alice")
        mine, other = await self.device_cookie(), await self.device_cookie()
        body = {"username": "alice", "password": "wrong!"}
        for _ in range(LOGINS_PER_CLIENT):
            self.assertEqual((await http(self.port, "POST", "/api/login", body, headers={"Cookie": mine})).status, 401)
        self.assertEqual((await http(self.port, "POST", "/api/login", body, headers={"Cookie": mine})).status, 429)
        # someone else behind the same tunnel (same 127.0.0.1) is not locked out
        ok = await http(self.port, "POST", "/api/login", {"username": "alice", "password": "secret1"},
                        headers={"Cookie": other})
        self.assertEqual(ok.status, 200, ok.text)

    async def test_registrations_per_device(self):
        cookie = await self.device_cookie()
        for i in range(REGISTRATIONS_PER_DEVICE):
            res = await http(self.port, "POST", "/api/register", {"username": f"user{i}", "password": "secret1"},
                             headers={"Cookie": cookie})
            self.assertEqual(res.status, 201, res.text)
        res = await http(self.port, "POST", "/api/register", {"username": "one-more", "password": "secret1"},
                         headers={"Cookie": cookie})
        self.assertEqual(res.status, 429)

    async def test_admin_sees_accounts_on_the_same_device(self):
        admin, _ = await self.register("boss")
        cookie = await self.device_cookie()
        for name in ("main", "smurf"):
            res = await http(self.port, "POST", "/api/register", {"username": name, "password": "secret1"},
                             headers={"Cookie": cookie})
            self.assertEqual(res.status, 201)
        await self.register("stranger")
        dossier = (await http(self.port, "GET", "/api/admin/people/main", token=admin)).json()
        self.assertEqual([r["name"] for r in dossier["sameDevice"]], ["smurf"])
        self.assertEqual(len(dossier["devices"]), 1)
        self.assertEqual(dossier["devices"][0]["others"], ["smurf"])
        sessions = dossier["sessions"]
        self.assertTrue(sessions and sessions[0]["deviceId"])
        a, b = self.server.db.get_user_by_name("main")["id"], self.server.db.get_user_by_name("smurf")["id"]
        c = self.server.db.get_user_by_name("stranger")["id"]
        self.assertTrue(self.server.db.share_device(a, b))
        self.assertFalse(self.server.db.share_device(a, c))

    async def test_socket_cap_per_device(self):
        class Fake:
            def __init__(self, ip, device):
                self.ip, self.device = ip, device
        self.server.hub.conns.update(Fake("127.0.0.1", "dev1") for _ in range(MAX_SOCKETS_PER_IP))
        try:
            self.assertTrue(self.server._too_many_sockets("127.0.0.1", "dev1"))
            self.assertFalse(self.server._too_many_sockets("127.0.0.1", "dev2"))
            self.assertFalse(self.server._too_many_sockets("127.0.0.1", None))
        finally:
            self.server.hub.conns = {c for c in self.server.hub.conns if not isinstance(c, Fake)}

    async def test_proxy_protocol_reaches_the_event_log(self):
        await self.server.stop()
        from chesslab.server.app import ChessServer, ServerConfig
        self.server = ChessServer(ServerConfig(port=0, db_path=self.db_path, stockfish=None, proxy_protocol=True))
        await self.server.start()
        self.port = self.server.port
        await self.register("alice")
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        body = b'{"username": "alice", "password": "secret1"}'
        writer.write(b"PROXY TCP4 203.0.113.9 127.0.0.1 51000 8080\r\n"
                     b"POST /api/login HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Type: application/json\r\n"
                     + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        out = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        self.assertIn(b"200 OK", out.split(b"\r\n")[0])
        login = self.server.db.events(kinds=["login"])[0]
        self.assertEqual(login["ip"], "203.0.113.9")


if __name__ == "__main__":
    unittest.main()
