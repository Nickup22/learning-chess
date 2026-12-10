"""Regression tests for the security review: header injection, engine option injection, abuse limits."""

import asyncio
import sys
import time
import unittest

from chesslab.server import botconfig
from chesslab.server.app import MAX_CHALLENGES_PER_USER, LOGIN_FAILURES_PER_ACCOUNT, SESSION_COOKIE
from chesslab.server.tournaments import MAX_TOURNAMENTS_PER_USER
from chesslab.uci import EngineError, UciEngine
from tests.helpers import http
from tests.test_server import PGN, ServerTestCase


class HeaderInjectionTest(ServerTestCase):
    async def test_redirects_cannot_add_headers(self):
        for path in ("/game/x%0d%0aSet-Cookie:%20chesslab_session=EVIL", "/@/a%0d%0aSet-Cookie:%20x=1",
                     "/game/x%0aX-Injected:%201"):
            with self.subTest(path=path):
                res = await http(self.port, "GET", path)
                self.assertEqual(res.status, 302)
                self.assertIsNone(res.header("set-cookie"))
                self.assertIsNone(res.header("x-injected"))
                self.assertNotIn("\r", res.header("location"))
                self.assertIn("%0D%0A" if "%0d" in path else "%0A", res.header("location"))
        self.assertEqual((await http(self.port, "GET", "/game/abc123")).header("location"), "/#/game/abc123")

    async def test_null_byte_in_static_path(self):
        self.assertEqual((await http(self.port, "GET", "/static/js%00/app.js")).status, 404)

    async def test_logout_refuses_other_origins(self):
        await self.register("alice")
        res = await http(self.port, "POST", "/api/login", {"username": "alice", "password": "secret1"})
        session = res.header("set-cookie").split(";")[0]
        res = await http(self.port, "POST", "/api/logout", {},
                         headers={"Cookie": session, "Origin": "http://evil.example"})
        self.assertEqual(res.status, 403)
        self.assertEqual((await http(self.port, "GET", "/api/me", headers={"Cookie": session})).json()["user"]["name"],
                         "alice")


class EngineOptionTest(ServerTestCase):
    def write_bots(self, data):
        import json
        import os
        with open(os.path.join(self.tmp.name, "bots.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    async def test_admin_cannot_set_file_options_or_inject_commands(self):
        admin, _ = await self.register("admin1")
        self.write_bots({"bots": [{"name": "Fishy", "command": [sys.executable, "-m", "chesslab.engine"],
                                   "profiles": [{"id": "weak", "options": {"Level": 1}}]}]})
        await http(self.port, "POST", "/api/admin/bots/reload", {}, token=admin)
        for options in ({"Debug Log File": "/tmp/owned"}, {"EvalFile": "/etc/passwd"}, {"SyzygyPath": "/"},
                        {"Level": "1\nsetoption name Debug Log File value /tmp/owned"},
                        {"Level\nquit": 1}):
            with self.subTest(options=options):
                res = await http(self.port, "POST", "/api/admin/bots/Fishy",
                                 {"profiles": [{"id": "x", "options": options}]}, token=admin)
                self.assertEqual(res.status, 400, res.text)
        ok = await http(self.port, "POST", "/api/admin/bots/Fishy",
                        {"profiles": [{"id": "x", "options": {"Level": 3, "Hash": 16}}]}, token=admin)
        self.assertEqual(ok.status, 200, ok.text)

    def test_stored_overrides_are_checked_again(self):
        spec = botconfig.parse_bot({"name": "Fishy", "command": "x"}, 0)
        with self.assertRaises(botconfig.BotConfigError):
            botconfig.apply_override(spec, {"profiles": [{"id": "x", "options": {"Debug Log File": "/tmp/a"}}]})

    async def test_uci_refuses_line_breaks(self):
        engine = await UciEngine.start([sys.executable, "-m", "chesslab.engine"])
        try:
            with self.assertRaises(EngineError):
                await engine.set_option("Level", "1\nquit")
        finally:
            await engine.quit()


class AbuseLimitTest(ServerTestCase):
    async def test_login_lockout_per_account(self):
        await self.register("alice")
        self.server._login_failures["alice"].extend([time.time()] * LOGIN_FAILURES_PER_ACCOUNT)
        res = await http(self.port, "POST", "/api/login", {"username": "ALICE", "password": "secret1"})
        self.assertEqual(res.status, 429)
        self.assertIsNone(res.header("set-cookie"))
        self.server._login_failures["alice"].clear()
        res = await http(self.port, "POST", "/api/login", {"username": "alice", "password": "secret1"})
        self.assertEqual(res.status, 200)
        self.assertIn(SESSION_COOKIE, res.header("set-cookie"))

    async def test_failed_logins_are_counted(self):
        await self.register("alice")
        for _ in range(3):
            await http(self.port, "POST", "/api/login", {"username": "alice", "password": "wrong!"})
        self.assertEqual(len(self.server._login_failures["alice"]), 3)

    async def test_challenge_cap(self):
        ta, _ = await self.register("alice")
        await self.register("bob")
        a = await self.ws(ta)
        for _ in range(MAX_CHALLENGES_PER_USER):
            self.assertEqual((await a.request({"t": "challenge", "to": "bob"}))["t"], "challengeSent")
        res = await a.request({"t": "challenge", "to": "bob"})
        self.assertEqual(res.get("code"), "too_many_challenges", res)

    async def test_tournament_cap(self):
        admin, _ = await self.register("admin1")
        user, _ = await self.register("someone")
        body = {"kind": "roundrobin", "tc": None}
        for _ in range(MAX_TOURNAMENTS_PER_USER):
            self.assertEqual((await http(self.port, "POST", "/api/tournaments", body, token=user)).status, 201)
        res = await http(self.port, "POST", "/api/tournaments", body, token=user)
        self.assertEqual(res.status, 400)
        self.assertEqual(res.json()["code"], "too_many_tournaments")
        for _ in range(MAX_TOURNAMENTS_PER_USER + 1):   # the administrator is not limited
            self.assertEqual((await http(self.port, "POST", "/api/tournaments", body, token=admin)).status, 201)

    async def test_analysis_cap(self):
        await self.register("admin1")
        token, _ = await self.register("someone")
        res = await http(self.port, "POST", "/api/import", {"pgn": "\n\n".join([PGN] * 4)}, token=token)
        ids = res.json()["games"]
        statuses = [(await http(self.port, "POST", f"/api/games/{gid}/analysis", {}, token=token)).status
                    for gid in ids]
        self.assertEqual(statuses, [200, 200, 200, 429])
        # Asking again for a review that is already running is not a new request.
        self.assertEqual((await http(self.port, "POST", f"/api/games/{ids[0]}/analysis", {}, token=token)).status, 200)

    async def test_socket_cap_per_address(self):
        class Fake:
            def __init__(self, ip):
                self.ip = ip
        self.server.hub.conns.update(Fake("203.0.113.7") for _ in range(40))
        self.server.hub.conns.update(Fake("127.0.0.1") for _ in range(40))
        try:
            self.assertTrue(self.server._too_many_sockets("203.0.113.7"))
            self.assertFalse(self.server._too_many_sockets("203.0.113.8"))
            self.assertFalse(self.server._too_many_sockets("127.0.0.1"))   # a reverse proxy without --trust-proxy
        finally:
            self.server.hub.conns = {c for c in self.server.hub.conns if not isinstance(c, Fake)}


if __name__ == "__main__":
    unittest.main()


class AdminSessionOnlyTest(ServerTestCase):
    async def api_token(self, session_token: str) -> str:
        res = await http(self.port, "POST", "/api/tokens", {"name": "script"}, token=session_token)
        self.assertEqual(res.status, 201, res.text)
        return res.json()["token"]

    async def test_api_tokens_cannot_use_admin_pages(self):
        admin, _ = await self.register("boss")          # the first account is the admin
        api = await self.api_token(admin)
        res = await http(self.port, "GET", "/api/admin/status", token=api)
        self.assertEqual(res.status, 403)
        self.assertEqual(res.json()["code"], "admin_session_required")
        self.assertEqual((await http(self.port, "GET", "/api/admin/status", token=admin)).status, 200)
        res = await http(self.port, "POST", "/api/login", {"username": "boss", "password": "secret1"})
        cookie = res.header("set-cookie").split(";")[0]
        self.assertEqual((await http(self.port, "GET", "/api/admin/status", headers={"Cookie": cookie})).status, 200)

    async def test_non_admin_still_forbidden(self):
        await self.register("boss")
        user, _ = await self.register("pleb")
        res = await http(self.port, "GET", "/api/admin/status", token=user)
        self.assertEqual(res.status, 403)
        self.assertNotIn("admin_session_required", res.text)

    async def test_option_lets_api_tokens_in(self):
        admin, _ = await self.register("boss")
        api = await self.api_token(admin)
        self.server.config.admin_api_tokens = True
        self.assertEqual((await http(self.port, "GET", "/api/admin/status", token=api)).status, 200)
