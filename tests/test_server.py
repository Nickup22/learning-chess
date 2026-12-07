"""End-to-end tests: a real ChessServer on a random port, driven over HTTP and WebSocket."""

import asyncio
import json
import os
import sys
import tempfile
import unittest

from chesslab.__main__ import join_token_arg
from chesslab.bridge import EngineBridge
from chesslab.server import auth
from chesslab.server.app import SESSION_COOKIE, ChessServer, ServerConfig
from tests.helpers import WsClient, http

FOOLS_MATE = ["f2f3", "e7e5", "g2g4", "d8h4"]

PGN = """[Event "Opera game"]
[White "Morphy"]
[Black "Duke & Count"]
[WhiteElo "2690"]
[Result "1-0"]

1. e4 e5 2. Nf3 d6 3. d4 Bg4 4. dxe5 Bxf3 5. Qxf3 dxe5 6. Bc4 Nf6 7. Qb3 Qe7
8. Nc3 c6 9. Bg5 b5 10. Nxb5 cxb5 11. Bxb5+ Nbd7 12. O-O-O Rd8 13. Rxd7 Rxd7
14. Rd1 Qe6 15. Bxd7+ Nxd7 16. Qb8+ Nxb8 17. Rd8# 1-0
"""


class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.sqlite3")
        self.server = await self.start_server()
        self.clients: list[WsClient] = []

    async def start_server(self) -> ChessServer:
        server = ChessServer(ServerConfig(port=0, db_path=self.db_path, stockfish=None))
        await server.start()
        self.port = server.port
        return server

    async def asyncTearDown(self):
        for client in self.clients:
            await client.close()
        await self.server.stop()
        self.tmp.cleanup()

    # -- helpers

    async def register(self, name: str, password: str = "secret1"):
        res = await http(self.port, "POST", "/api/register", {"username": name, "password": password})
        self.assertEqual(res.status, 201, res.text)
        data = res.json()
        return data["token"], data["user"]

    async def ws(self, token: str | None = None, welcome: bool = True) -> WsClient:
        client = await WsClient.open(self.port, token)
        self.clients.append(client)
        if welcome:
            await client.expect("welcome")
        return client

    async def start_game(self, a: WsClient, b: WsClient, b_name: str, tc=None, rated=False) -> dict:
        """a challenges b as white; returns the game JSON."""
        sent = await a.request({"t": "challenge", "to": b_name, "tc": tc, "rated": rated, "color": "white"})
        self.assertEqual(sent["t"], "challengeSent", sent)
        incoming = await b.expect("challenge")
        await b.send({"t": "acceptChallenge", "challenge": incoming["challenge"]["id"]})
        game = (await a.expect("gameStart"))["game"]
        self.assertEqual((await b.expect("gameStart"))["game"]["id"], game["id"])
        return game

    async def play(self, game_id: str, players: list[WsClient], moves: list[str]) -> None:
        """Alternate moves between players[0] (white) and players[1] (black), waiting for each echo."""
        for i, uci in enumerate(moves):
            await players[i % 2].send({"t": "move", "game": game_id, "move": uci})
            for p in players:
                await p.expect("gameMove", pred=lambda m, n=i + 1: m["game"] == game_id and m["ply"] == n)

    @staticmethod
    async def game_end(client: WsClient, game_id: str, timeout: float = 10.0) -> dict:
        return await client.expect("gameEnd", timeout, lambda m: m["game"] == game_id)


class TokenTest(unittest.TestCase):
    def test_tokens_never_look_like_options(self):
        # A token starting with "-" broke "--token TOKEN" on the command line (1 in 64 before).
        self.assertFalse(any(auth.new_token().startswith("-") for _ in range(3000)))
        self.assertEqual(join_token_arg(["bridge", "--token", "-abc", "-v"]), ["bridge", "--token=-abc", "-v"])
        self.assertEqual(join_token_arg(["--token"]), ["--token"])


class AuthTest(ServerTestCase):
    async def test_register_login_logout(self):
        token, user = await self.register("alice")
        self.assertEqual(user["name"], "alice")
        self.assertEqual(user["ratings"], {})  # categories appear once played

        for body, status in [({"username": "alice", "password": "secret1"}, 409),
                             ({"username": "ALICE", "password": "secret1"}, 409),
                             ({"username": "x", "password": "secret1"}, 400),
                             ({"username": "bad name", "password": "secret1"}, 400),
                             ({"username": "bobby", "password": "123"}, 400),
                             ({"username": "ChessLab", "password": "secret1"}, 400)]:
            with self.subTest(body=body):
                res = await http(self.port, "POST", "/api/register", body)
                self.assertEqual(res.status, status, res.text)

        res = await http(self.port, "POST", "/api/login", {"username": "alice", "password": "wrong!"})
        self.assertEqual(res.status, 401)
        res = await http(self.port, "POST", "/api/login", {"username": "alice", "password": "secret1"})
        self.assertEqual(res.status, 200)
        cookie = res.header("set-cookie")
        self.assertIn(SESSION_COOKIE, cookie)
        self.assertIn("HttpOnly", cookie)
        session = cookie.split(";")[0]

        res = await http(self.port, "GET", "/api/me", headers={"Cookie": session})
        self.assertEqual(res.json()["user"]["name"], "alice")
        res = await http(self.port, "GET", "/api/me", token=token)
        self.assertEqual(res.json()["user"]["name"], "alice")
        self.assertIsNone((await http(self.port, "GET", "/api/me", token="nope")).json()["user"])

        # CSRF: cookie-authenticated writes from another origin are refused, JSON-only bodies are required.
        res = await http(self.port, "POST", "/api/account/profile", {"bio": "x"},
                         headers={"Cookie": session, "Origin": "http://evil.example"})
        self.assertEqual(res.status, 403)
        res = await http(self.port, "POST", "/api/account/profile", raw=b"bio=x",
                         headers={"Cookie": session, "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(res.status, 415)
        res = await http(self.port, "POST", "/api/account/profile", {"bio": "привет"},
                         headers={"Cookie": session, "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(res.json()["user"]["bio"], "привет")

        await http(self.port, "POST", "/api/logout", {}, headers={"Cookie": session})
        self.assertIsNone((await http(self.port, "GET", "/api/me", headers={"Cookie": session})).json()["user"])

    async def test_tokens_and_bot_upgrade(self):
        token, _ = await self.register("botmaker")
        res = await http(self.port, "POST", "/api/tokens", {"name": "engine"}, token=token)
        self.assertEqual(res.status, 201)
        api_token, token_id = res.json()["token"], res.json()["id"]
        self.assertEqual((await http(self.port, "GET", "/api/me", token=api_token)).json()["user"]["name"],
                         "botmaker")
        names = [t["name"] for t in (await http(self.port, "GET", "/api/tokens", token=token)).json()]
        self.assertIn("engine", names)
        self.assertEqual((await http(self.port, "POST", "/api/account/bot", {}, token=api_token)).status, 200)
        user = (await http(self.port, "GET", "/api/users/botmaker")).json()
        self.assertTrue(user["bot"])
        self.assertEqual(user["title"], "BOT")
        self.assertEqual((await http(self.port, "DELETE", f"/api/tokens/{token_id}", token=token)).status, 200)
        self.assertIsNone((await http(self.port, "GET", "/api/me", token=api_token)).json()["user"])
        self.assertEqual((await http(self.port, "GET", "/api/tokens")).status, 401)

    async def test_websocket_auth(self):
        token, _ = await self.register("wsuser")
        anon = await WsClient.open(self.port)
        self.clients.append(anon)
        welcome = await anon.expect("welcome")
        self.assertIsNone(welcome["user"])
        self.assertRegex(welcome["client"], r"^[0-9a-f]{12}$")   # site fingerprint for auto-reload
        err = await anon.request({"t": "seek", "tc": "5+0"})
        self.assertEqual((err["t"], err["code"]), ("error", "unauthorized"))
        await anon.send({"t": "hello", "token": token})
        self.assertEqual((await anon.expect("welcome"))["user"]["name"], "wsuser")
        self.assertEqual((await anon.request({"t": "nope"}))["code"], "unknown_type")
        self.assertEqual((await anon.request({"t": "ping"}))["t"], "pong")

        # A session cookie sent by a foreign page must not authenticate the socket.
        res = await http(self.port, "POST", "/api/login", {"username": "wsuser", "password": "secret1"})
        cookie = res.header("set-cookie").split(";")[0]
        evil = await WsClient.open(self.port, headers={"Cookie": cookie, "Origin": "http://evil.example"})
        self.clients.append(evil)
        self.assertIsNone((await evil.expect("welcome"))["user"])
        same = await WsClient.open(self.port, headers={"Cookie": cookie, "Origin": f"http://127.0.0.1:{self.port}"})
        self.clients.append(same)
        self.assertEqual((await same.expect("welcome"))["user"]["name"], "wsuser")


class RateLimitTest(ServerTestCase):
    async def test_moves_have_their_own_budget(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob", tc=None)
        for _ in range(59):  # + the challenge = 60 messages, the per-window budget
            await a.send({"t": "ping"})
        for _ in range(59):
            await a.expect("pong")
        error = await a.request({"t": "ping"})
        self.assertEqual(error["code"], "rate_limited")
        # Moves still go through: a fast bot must not stall its games.
        await self.play(game["id"], [a, b], ["e2e4", "e7e5", "g1f3"])


class AdminTest(ServerTestCase):
    async def test_first_user_is_admin(self):
        ta, alice = await self.register("alice")
        tb, bob = await self.register("bob")
        me_a = (await http(self.port, "GET", "/api/me", token=ta)).json()["user"]
        me_b = (await http(self.port, "GET", "/api/me", token=tb)).json()["user"]
        self.assertTrue(me_a["admin"])
        self.assertFalse(me_b["admin"])
        self.assertEqual((await http(self.port, "GET", "/api/admin/status", token=tb)).status, 403)
        self.assertEqual((await http(self.port, "GET", "/api/admin/status")).status, 401)
        status = (await http(self.port, "GET", "/api/admin/status", token=ta)).json()
        self.assertGreaterEqual(status["engines"]["slots"], 1)
        self.assertIn("memTotal", status["system"])
        self.assertTrue(status["registration"])

    async def test_settings_and_moderation(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        res = await http(self.port, "POST", "/api/admin/settings", {"registration": False, "workers": 1}, token=ta)
        self.assertEqual(res.status, 200)
        self.assertFalse(res.json()["registration"])
        self.assertEqual(res.json()["engines"]["slots"], 1)
        res = await http(self.port, "POST", "/api/register", {"username": "carol", "password": "secret1"})
        self.assertEqual(res.status, 403)
        stats = (await http(self.port, "GET", "/api/stats")).json()
        self.assertFalse(stats["registration"])
        res = await http(self.port, "POST", "/api/admin/users/bob", {"disabled": True}, token=ta)
        self.assertTrue(res.json()["disabled"])
        self.assertEqual((await http(self.port, "GET", "/api/me", token=tb)).json()["user"], None)
        res = await http(self.port, "POST", "/api/login", {"username": "bob", "password": "secret1"})
        self.assertEqual(res.status, 401)
        res = await http(self.port, "POST", "/api/admin/users/alice", {"admin": False}, token=ta)
        self.assertEqual(res.status, 400)   # an admin cannot lock themselves out


class ServerBotsTest(ServerTestCase):
    def write_bots(self, data) -> None:
        with open(os.path.join(self.tmp.name, "bots.json"), "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))

    async def test_bots_file_and_admin_edits(self):
        admin, _ = await self.register("admin1")
        self.write_bots({"bots": [{
            "name": "Fishy", "description": "Тестовый движок", "command": [sys.executable, "-m", "chesslab.engine"],
            "maxGames": 4,
            "profiles": [{"id": "weak", "name": "Слабый", "options": {"Level": 1}, "ratingHint": 600},
                         {"id": "random", "name": "Случайный", "options": {"Level": 0}, "movetime": 50}]}]})
        res = (await http(self.port, "POST", "/api/admin/bots/reload", {}, token=admin)).json()
        fishy = next(b for b in res["bots"] if b["name"] == "Fishy")
        self.assertEqual((fishy["source"], len(fishy["profiles"])), ("file", 2))
        self.assertIsNone(res["error"])
        bots = (await http(self.port, "GET", "/api/bots")).json()
        listed = next(b for b in bots if b["name"] == "Fishy")
        self.assertTrue(listed["hosted"])
        self.assertEqual([p["id"] for p in listed["profiles"]], ["weak", "random"])

        h = await self.ws(admin)
        await h.send({"t": "challenge", "to": "Fishy", "profile": "random", "tc": None, "color": "white"})
        game = (await h.expect("gameStart", timeout=10))["game"]
        await h.send({"t": "move", "game": game["id"], "move": "e2e4"})
        await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 2)

        check = (await http(self.port, "POST", "/api/admin/bots/Fishy/check", {}, token=admin)).json()
        self.assertTrue(check["ok"])
        self.assertIn("Level", check["options"])
        hacked = await http(self.port, "POST", "/api/admin/bots/Fishy", {"command": "rm -rf /"}, token=admin)
        self.assertEqual(hacked.status, 400)       # commands only come from the file on the server
        res = (await http(self.port, "POST", "/api/admin/bots/Fishy",
                          {"profiles": [{"id": "only", "name": "Единственный", "options": {"Level": 2}}]},
                          token=admin)).json()
        self.assertEqual([p["id"] for p in next(b for b in res["bots"] if b["name"] == "Fishy")["profiles"]], ["only"])
        await http(self.port, "POST", "/api/admin/bots/Fishy", {"enabled": False}, token=admin)
        self.assertNotIn("Fishy", [b["name"] for b in (await http(self.port, "GET", "/api/bots")).json()])
        res = (await http(self.port, "POST", "/api/admin/bots/Fishy", {"reset": True}, token=admin)).json()
        fishy = next(b for b in res["bots"] if b["name"] == "Fishy")
        self.assertTrue(fishy["enabled"])
        self.assertEqual(len(fishy["profiles"]), 2)

    async def test_bad_bots_file_is_reported(self):
        admin, _ = await self.register("admin1")
        self.write_bots('{"bots": [{"name": "x"}]}')
        res = (await http(self.port, "POST", "/api/admin/bots/reload", {}, token=admin)).json()
        self.assertIn("bots[0]", res["error"])
        self.assertEqual([b["name"] for b in res["bots"]], ["ChessLab"])   # the server keeps working
        user, _ = await self.register("user1")
        self.assertEqual((await http(self.port, "GET", "/api/admin/bots", token=user)).status, 403)

    async def test_every_request_with_id_is_answered(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob")
        ack = await a.request({"t": "move", "game": game["id"], "move": "e2e4"})
        self.assertEqual(ack["t"], "ack")


class GameFlowTest(ServerTestCase):
    async def test_seek_mate_and_ratings(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        lobby = await b.request({"t": "subscribe", "room": "lobby"})
        self.assertEqual(lobby["t"], "lobby")
        added = await a.request({"t": "seek", "tc": "3+2", "rated": True})
        self.assertEqual(added["t"], "seekAdded")
        await b.send({"t": "seek", "tc": "3+2", "rated": True})
        game = (await a.expect("gameStart"))["game"]
        await b.expect("gameStart")
        self.assertTrue(game["rated"])
        self.assertEqual(game["perf"], "blitz")
        players = {game["white"]["name"]: None, game["black"]["name"]: None}
        white, black = (a, b) if game["white"]["name"] == "alice" else (b, a)
        self.assertEqual(set(players), {"alice", "bob"})

        # Illegal move and wrong turn are rejected.
        self.assertEqual((await black.request({"t": "move", "game": game["id"], "move": "e7e5"}))["code"],
                         "not_your_turn")
        self.assertEqual((await white.request({"t": "move", "game": game["id"], "move": "e2e5"}))["code"],
                         "illegal_move")

        await self.play(game["id"], [white, black], FOOLS_MATE)
        end = await self.game_end(a, game["id"])
        self.assertEqual((end["status"], end["result"], end["winner"]), ("mate", "0-1", "black"))
        self.assertGreater(end["ratingDiff"]["black"], 0)
        self.assertLess(end["ratingDiff"]["white"], 0)

        black_name = game["black"]["name"]
        user = (await http(self.port, "GET", f"/api/users/{black_name}")).json()
        self.assertGreater(user["ratings"]["blitz"]["rating"], 1500)
        self.assertEqual(user["ratings"]["blitz"]["wins"], 1)
        games = (await http(self.port, "GET", f"/api/users/{black_name}/games")).json()
        self.assertEqual([g["id"] for g in games], [game["id"]])

        stored = (await http(self.port, "GET", f"/api/games/{game['id']}")).json()
        self.assertEqual(stored["moves"], FOOLS_MATE)
        self.assertEqual(stored["san"][-1], "Qh4#")
        res = await http(self.port, "GET", f"/api/games/{game['id']}/pgn")
        self.assertTrue(res.header("content-type").startswith("application/x-chess-pgn"))
        self.assertIn('[Result "0-1"]', res.text)
        self.assertRegex(res.text, r"2\. g4 \{\[%clk 0:03:0\d\]\}")  # +2 s increment once the clock runs
        self.assertIn("Qh4#", res.text)
        self.assertIn('[TimeControl "180+2"]', res.text)
        all_pgn = await http(self.port, "GET", f"/api/users/{black_name}/games.pgn")
        self.assertIn("Qh4#", all_pgn.text)

    async def test_challenges_abort_draw_resign(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)

        # decline
        sent = await a.request({"t": "challenge", "to": "bob", "tc": "5+0"})
        cid = sent["challenge"]["id"]
        await b.expect("challenge")
        await b.send({"t": "declineChallenge", "challenge": cid, "reason": "занят"})
        declined = await a.expect("challengeDeclined")
        self.assertEqual((declined["id"], declined["reason"]), (cid, "занят"))
        # cancel
        sent = await a.request({"t": "challenge", "to": "bob", "tc": "5+0"})
        await b.expect("challenge")
        await a.send({"t": "cancelChallenge", "challenge": sent["challenge"]["id"]})
        await b.expect("challengeCanceled")
        # errors
        self.assertEqual((await a.request({"t": "challenge", "to": "alice"}))["code"], "bad_request")
        self.assertEqual((await a.request({"t": "challenge", "to": "nobody"}))["code"], "not_found")
        self.assertEqual((await a.request({"t": "challenge", "to": "bob", "tc": "abc"}))["code"],
                         "bad_time_control")

        # abort before the second move
        game = await self.start_game(a, b, "bob", tc="5+0")
        await a.send({"t": "abort", "game": game["id"]})
        end = await self.game_end(b, game["id"])
        self.assertEqual((end["status"], end["result"]), ("aborted", "*"))

        # draw by agreement
        game = await self.start_game(a, b, "bob", tc="5+0")
        await self.play(game["id"], [a, b], ["e2e4", "e7e5"])
        self.assertEqual((await a.request({"t": "abort", "game": game["id"]}))["code"], "too_late")
        await a.send({"t": "draw", "game": game["id"], "offer": True})
        self.assertEqual((await b.expect("drawOffer"))["by"], "white")
        await b.send({"t": "draw", "game": game["id"], "offer": False})
        await a.expect("drawDeclined")
        await a.send({"t": "draw", "game": game["id"], "offer": True})
        await b.expect("drawOffer")
        await b.send({"t": "draw", "game": game["id"], "offer": True})
        end = await self.game_end(a, game["id"])
        self.assertEqual((end["status"], end["result"]), ("draw", "1/2-1/2"))

        # resignation and rematch
        game = await self.start_game(a, b, "bob", tc="5+0")
        await self.play(game["id"], [a, b], ["d2d4", "d7d5"])
        await b.send({"t": "resign", "game": game["id"]})
        end = await self.game_end(a, game["id"])
        self.assertEqual((end["status"], end["result"], end["winner"]), ("resign", "1-0", "white"))
        rematch = await a.request({"t": "rematch", "game": game["id"]})
        self.assertEqual(rematch["challenge"]["color"], "black")
        await b.expect("challenge")
        await b.send({"t": "rematch", "game": game["id"]})  # accepting by asking for a rematch too
        new_game = (await a.expect("gameStart"))["game"]
        self.assertEqual((new_game["white"]["name"], new_game["black"]["name"]), ("bob", "alice"))

    async def test_timeout(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        # 0 base + 1 s increment: the clock starts after both first moves with nothing on it.
        game = await self.start_game(a, b, "bob", tc={"base": 0, "inc": 1})
        await self.play(game["id"], [a, b], ["e2e4", "e7e5"])
        end = await self.game_end(b, game["id"], timeout=5)
        self.assertEqual((end["status"], end["result"]), ("timeout", "0-1"))

    async def test_bot_replies(self):
        ta, _ = await self.register("human")
        h = await self.ws(ta)
        bots = (await http(self.port, "GET", "/api/bots")).json()
        chesslab = next(bot for bot in bots if bot["name"] == "ChessLab")
        self.assertTrue(chesslab["hosted"])
        self.assertEqual(chesslab["profiles"][0]["id"], "0")
        await h.send({"t": "challenge", "to": "ChessLab", "profile": "0", "tc": "5+0", "color": "white"})
        game = (await h.expect("gameStart"))["game"]
        self.assertEqual(game["black"]["name"], "ChessLab")
        self.assertEqual(game["black"]["profile"], {"id": "0", "name": "Случайные ходы"})
        self.assertTrue(game["assists"])
        await h.send({"t": "move", "game": game["id"], "move": "e2e4"})
        reply = await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 2)
        self.assertEqual(reply["turn"], "white")
        self.assertTrue(reply["legal"])
        await h.send({"t": "draw", "game": game["id"]})
        await h.expect("drawDeclined", timeout=20)  # bots decline early draws
        await h.send({"t": "resign", "game": game["id"]})
        self.assertEqual((await self.game_end(h, game["id"]))["result"], "0-1")
        stored = (await http(self.port, "GET", f"/api/games/{game['id']}")).json()
        self.assertEqual(stored["black"]["profile"]["id"], "0")

    async def test_bot_profiles_and_ratings(self):
        ta, _ = await self.register("human")
        h = await self.ws(ta)
        err = await h.request({"t": "challenge", "to": "ChessLab", "profile": "99", "tc": "5+0"})
        self.assertEqual(err["code"], "bad_profile")
        # Default profile when none is given.
        await h.send({"t": "challenge", "to": "ChessLab", "tc": "5+0", "rated": True, "color": "white"})
        game = (await h.expect("gameStart"))["game"]
        self.assertTrue(game["rated"])
        self.assertFalse(game["assists"])          # no help in rated games
        profile = game["black"]["profile"]["id"]
        self.assertEqual(game["black"]["rating"], next(
            p["ratingHint"] for p in (await http(self.port, "GET", "/api/users/ChessLab")).json()["profiles"]
            if p["id"] == profile))                # a fresh profile starts at its hint
        await h.send({"t": "move", "game": game["id"], "move": "e2e4"})
        await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 2)
        await h.send({"t": "resign", "game": game["id"]})
        end = await self.game_end(h, game["id"])
        self.assertIsNotNone(end["ratingDiff"])
        user = (await http(self.port, "GET", "/api/users/ChessLab")).json()
        rated = next(p for p in user["profiles"] if p["id"] == profile)
        self.assertEqual(rated["ratings"]["blitz"]["games"], 1)
        top = (await http(self.port, "GET", "/api/leaderboard/blitz?who=bots")).json()
        self.assertEqual(top[0]["profile"]["id"], profile)

    async def test_external_bot_profiles(self):
        tb, _ = await self.register("MyEngine")
        res = await http(self.port, "POST", "/api/account/bot", {}, token=tb)
        self.assertEqual(res.status, 200)
        bot = await self.ws(tb)
        reply = await bot.request({"t": "botProfiles", "profiles": [
            {"id": "gpt-6-high", "name": "GPT-6 · high", "ratingHint": 1800}, {"id": "gpt-5-low", "name": "GPT-5"}]})
        self.assertEqual([p["id"] for p in reply["profiles"]], ["gpt-6-high", "gpt-5-low"])
        bad = await bot.request({"t": "botProfiles", "profiles": [{"id": "bad id!"}]})
        self.assertEqual(bad["code"], "bad_profiles")
        ta, _ = await self.register("human")
        h = await self.ws(ta)
        sent = await h.request({"t": "challenge", "to": "MyEngine", "profile": "gpt-5-low", "tc": "3+2"})
        self.assertEqual(sent["challenge"]["dest"]["profile"]["name"], "GPT-5")
        incoming = await bot.expect("challenge")
        self.assertEqual(incoming["challenge"]["dest"]["profile"]["id"], "gpt-5-low")
        await bot.send({"t": "acceptChallenge", "challenge": incoming["challenge"]["id"]})
        game = (await h.expect("gameStart"))["game"]
        bot_color = "white" if game["white"]["name"] == "MyEngine" else "black"
        self.assertEqual(game[bot_color]["profile"]["id"], "gpt-5-low")

    async def test_bridge_plays_with_profiles(self):
        tb, _ = await self.register("Bridged")
        self.assertEqual((await http(self.port, "POST", "/api/account/bot", {}, token=tb)).status, 200)
        bridge = EngineBridge(f"ws://127.0.0.1:{self.port}/ws", tb, "builtin", movetime=50, profiles=[
            {"id": "weak", "name": "Слабый", "options": {"Level": 1}},
            {"id": "random", "name": "Случайный", "options": {"Level": 0}}])
        task = asyncio.create_task(bridge.run())
        try:
            for _ in range(100):
                user = (await http(self.port, "GET", "/api/users/Bridged")).json()
                if user.get("profiles"):
                    break
                await asyncio.sleep(0.05)
            self.assertEqual([p["id"] for p in user["profiles"]], ["weak", "random"])
            ta, _ = await self.register("human")
            h = await self.ws(ta)
            await h.send({"t": "challenge", "to": "Bridged", "profile": "random", "tc": None, "color": "white"})
            game = (await h.expect("gameStart", timeout=10))["game"]
            self.assertEqual(game["black"]["profile"]["name"], "Случайный")
            await h.send({"t": "move", "game": game["id"], "move": "e2e4"})
            await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 2)
            await h.send({"t": "takeback", "game": game["id"]})   # an external bot is asked, and says no
            await h.expect("takebackDeclined", timeout=10)
        finally:
            await bridge.close()
            await asyncio.gather(task, return_exceptions=True)

    async def test_standalone_bot_client(self):
        """The one-file client from the site plays without anything from the chesslab package."""
        res = await http(self.port, "GET", "/static/downloads/chesslab-bot.py")
        self.assertEqual(res.status, 200)
        self.assertIn("standard library only", res.text)
        tb, _ = await self.register("Standalone")
        await http(self.port, "POST", "/api/account/bot", {}, token=tb)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script = os.path.join(root, "chesslab", "web", "downloads", "chesslab-bot.py")
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", script, "--server", f"http://127.0.0.1:{self.port}", "--token", tb,
            "--engine", f"{sys.executable} -m chesslab.engine", "--option", "Level=0", "--movetime", "50",
            cwd=root, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            for _ in range(100):
                if (await http(self.port, "GET", "/api/users/Standalone")).json()["online"]:
                    break
                await asyncio.sleep(0.1)
            ta, _ = await self.register("human")
            h = await self.ws(ta)
            await h.send({"t": "challenge", "to": "Standalone", "tc": "5+0", "color": "white"})
            game = (await h.expect("gameStart", timeout=15))["game"]
            await h.send({"t": "move", "game": game["id"], "move": "e2e4"})
            await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 2)
            await h.send({"t": "move", "game": game["id"], "move": "d2d4"})
            await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 4)
        finally:
            proc.terminate()
            await proc.wait()

    async def test_takeback_and_assists_against_bot(self):
        ta, _ = await self.register("human")
        h = await self.ws(ta)
        await h.send({"t": "challenge", "to": "ChessLab", "profile": "0", "tc": None, "color": "white"})
        game = (await h.expect("gameStart"))["game"]
        gid = game["id"]
        hint = await h.request({"t": "assist", "game": gid, "kind": "hint"}, timeout=30)
        self.assertIn(hint["move"], game["legal"])
        await h.send({"t": "move", "game": gid, "move": "e2e4"})
        await h.expect("gameMove", timeout=20, pred=lambda m: m.get("game") == gid and m["ply"] == 2)
        threat = await h.request({"t": "assist", "game": gid, "kind": "threat"}, timeout=30)
        self.assertEqual(threat["kind"], "threat")
        review = await h.request({"t": "assist", "game": gid, "kind": "review"}, timeout=30)
        self.assertEqual((review["ply"], review["move"]), (0, "e2e4"))
        self.assertIn(review["class"], ("book", "best", "excellent", "good"))
        await h.send({"t": "takeback", "game": gid})
        back = await h.expect("takeback", timeout=10)
        self.assertEqual(back["plies"], 2)
        self.assertEqual(back["state"]["moves"], [])
        await h.send({"t": "move", "game": gid, "move": "d2d4"})
        await h.expect("gameMove", timeout=20, pred=lambda m: m.get("game") == gid and m["ply"] == 2)

    async def test_takeback_between_people(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob", tc="5+3")
        gid = game["id"]
        await self.play(gid, [a, b], ["e2e4", "e7e5"])
        no_help = await a.request({"t": "assist", "game": gid, "kind": "hint"})
        self.assertEqual(no_help["code"], "no_assists")
        await a.send({"t": "takeback", "game": gid})
        offer = await b.expect("takebackOffer")
        self.assertEqual(offer["by"], "white")
        await b.send({"t": "takeback", "game": gid, "accept": False})
        await a.expect("takebackDeclined")
        await a.send({"t": "takeback", "game": gid})
        await b.expect("takebackOffer")
        await b.send({"t": "takeback", "game": gid, "accept": True})
        back = await a.expect("takeback")
        self.assertEqual((back["plies"], back["state"]["moves"]), (2, []))
        self.assertEqual(back["state"]["turn"], "white")

    async def test_no_takeback_in_rated_games(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob", tc="5+3", rated=True)
        await self.play(game["id"], [a, b], ["e2e4", "e7e5"])
        err = await a.request({"t": "takeback", "game": game["id"]})
        self.assertEqual(err["code"], "takeback_rated")

    async def test_restore_after_restart(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob", tc=None)
        await self.play(game["id"], [a, b], ["e2e4", "c7c5", "g1f3"])
        for client in self.clients:
            await client.close()
        self.clients.clear()
        await self.server.stop()

        self.server = await self.start_server()
        b = await self.ws(tb, welcome=False)
        await b.expect("welcome")
        ongoing = await b.expect("ongoing")
        self.assertEqual([g["id"] for g in ongoing["games"]], [game["id"]])
        self.assertEqual(ongoing["games"][0]["moves"], ["e2e4", "c7c5", "g1f3"])
        await b.send({"t": "move", "game": game["id"], "move": "d7d6"})
        self.assertEqual((await b.expect("gameMove"))["san"], "d6")


class ArenaTest(ServerTestCase):
    async def wait_tournament(self, tid: str, status: str, timeout: float = 120.0) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            data = (await http(self.port, "GET", f"/api/tournaments/{tid}")).json()
            if data["status"] == status:
                return data
            if loop.time() > deadline:
                self.fail(f"tournament stuck: {data['status']} {data['played']}/{data['planned']}")
            await asyncio.sleep(0.2)

    async def test_roundrobin_of_hosted_profiles(self):
        ta, _ = await self.register("organizer")
        tb, _ = await self.register("stranger")
        res = await http(self.port, "POST", "/api/tournaments",
                         {"name": "Лестница", "kind": "roundrobin", "tc": None, "rounds": 1, "concurrency": 2},
                         token=ta)
        self.assertEqual(res.status, 201, res.text)
        tid = res.json()["id"]
        denied = await http(self.port, "POST", f"/api/tournaments/{tid}/join", {"bot": "ChessLab", "profile": "0"},
                            token=tb)
        self.assertEqual(denied.status, 400)     # only the organiser adds the server's bots
        for pid in ("0", "1", "2"):
            res = await http(self.port, "POST", f"/api/tournaments/{tid}/join", {"bot": "ChessLab", "profile": pid},
                             token=ta)
            self.assertEqual(res.status, 200, res.text)
        self.assertEqual(res.json()["planned"], 3)
        watcher = await self.ws(ta)
        snapshot = await watcher.request({"t": "subscribe", "room": f"tournament:{tid}"})
        self.assertEqual(snapshot["tournament"]["status"], "open")
        res = await http(self.port, "POST", f"/api/tournaments/{tid}/start", {}, token=ta)
        self.assertEqual(res.status, 200, res.text)
        data = await self.wait_tournament(tid, "finished")
        self.assertEqual(data["played"], 3)
        self.assertEqual(sum(s["score"] for s in data["standings"]), 3.0)
        self.assertTrue(all(p["status"] == "done" for p in data["pairings"]))
        update = await watcher.expect("tournament", pred=lambda m: m["tournament"]["status"] == "finished")
        self.assertEqual(update["tournament"]["id"], tid)
        pgn = (await http(self.port, "GET", f"/api/tournaments/{tid}/pgn")).text
        self.assertEqual(pgn.count('[Event "Лестница"]'), 3)
        self.assertIn('[WhiteProfile "', pgn)
        listing = (await http(self.port, "GET", "/api/tournaments")).json()
        self.assertEqual(listing["recent"][0]["id"], tid)

    async def test_external_bots_join_and_seek(self):
        ta, _ = await self.register("organizer")
        bots = []
        for name in ("EngineA", "EngineB"):
            token, _ = await self.register(name)
            await http(self.port, "POST", "/api/account/bot", {}, token=token)
            bots.append(await self.ws(token))
        res = await http(self.port, "POST", "/api/tournaments", {"kind": "gauntlet", "tc": "1+0", "rounds": 2},
                         token=ta)
        tid = res.json()["id"]
        for bot in bots:
            note = await bot.expect("tournamentOpen")
            self.assertEqual(note["tournament"]["id"], tid)
            joined = await bot.request({"t": "joinTournament", "tournament": tid})
            self.assertEqual(joined["t"], "tournament")
        human_join = await http(self.port, "POST", f"/api/tournaments/{tid}/join", {}, token=ta)
        self.assertEqual(human_join.status, 400)   # people do not play engine tournaments
        await http(self.port, "POST", f"/api/tournaments/{tid}/start", {}, token=ta)
        start = await bots[0].expect("gameStart", timeout=10)
        self.assertEqual(start["game"]["tournament"], tid)
        await http(self.port, "POST", f"/api/tournaments/{tid}/cancel", {}, token=ta)
        data = (await http(self.port, "GET", f"/api/tournaments/{tid}")).json()
        self.assertEqual(data["status"], "canceled")

        # The arena: bots looking for bot opponents by themselves.
        for bot in bots:
            added = await bot.request({"t": "seek", "tc": "3+2"})
            self.assertEqual(added["pool"], "bots")
        game = (await bots[0].expect("gameStart", timeout=10, pred=lambda m: not m["game"].get("tournament")))
        names = {game["game"]["white"]["name"], game["game"]["black"]["name"]}
        self.assertEqual(names, {"EngineA", "EngineB"})


class SocialTest(ServerTestCase):
    async def test_chat_and_messages(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        await a.request({"t": "subscribe", "room": "lobby"})
        await b.request({"t": "subscribe", "room": "lobby"})
        await a.send({"t": "chat", "room": "lobby", "text": "  всем привет  "})
        msg = await b.expect("chat")
        self.assertEqual((msg["room"], msg["user"], msg["text"]), ("lobby", "alice", "всем привет"))

        await a.send({"t": "chat", "room": "dm:bob", "text": "сыграем?"})
        msg = await b.expect("chat", pred=lambda m: m["room"].startswith("dm:"))
        self.assertEqual((msg["room"], msg["text"]), ("dm:alice", "сыграем?"))
        history = await b.request({"t": "chatHistory", "room": "dm:alice"})
        self.assertEqual([m["text"] for m in history["messages"]], ["сыграем?"])
        partners = (await http(self.port, "GET", "/api/messages", token=tb)).json()
        self.assertEqual([p["name"] for p in partners], ["alice"])
        self.assertEqual((await a.request({"t": "chat", "room": "dm:alice", "text": "x"}))["code"], "not_found")
        self.assertEqual((await a.request({"t": "chat", "room": "lobby", "text": "   "}))["code"], "empty")
        found = (await http(self.port, "GET", "/api/users?q=bo")).json()
        self.assertIn("bob", [u["name"] for u in found])

    async def test_watch_and_game_chat(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        tc, _ = await self.register("carol")
        a, b, c = await self.ws(ta), await self.ws(tb), await self.ws(tc)
        game = await self.start_game(a, b, "bob", tc="10+0")
        live = (await http(self.port, "GET", "/api/live")).json()
        self.assertEqual([g["id"] for g in live], [game["id"]])
        full = await c.request({"t": "watch", "game": game["id"]})
        self.assertEqual(full["game"]["id"], game["id"])
        self.assertEqual((await c.request({"t": "move", "game": game["id"], "move": "e2e4"}))["code"],
                         "not_player")
        await a.send({"t": "move", "game": game["id"], "move": "e2e4"})
        self.assertEqual((await c.expect("gameMove"))["san"], "e4")
        await c.send({"t": "chat", "room": f"game:{game['id']}", "text": "удачи"})
        self.assertEqual((await a.expect("chat"))["text"], "удачи")


class ToolsTest(ServerTestCase):
    async def test_import_and_export(self):
        token, _ = await self.register("collector")
        self.assertEqual((await http(self.port, "POST", "/api/import", {"pgn": PGN})).status, 401)
        res = await http(self.port, "POST", "/api/import", {"pgn": PGN + "\n[Event \"bad\"]\n\n1. e5 *\n"},
                         token=token)
        data = res.json()
        self.assertEqual(len(data["games"]), 1)
        self.assertEqual(len(data["errors"]), 1)
        game = (await http(self.port, "GET", f"/api/games/{data['games'][0]}")).json()
        self.assertEqual(game["san"][-1], "Rd8#")
        self.assertEqual((game["white"]["name"], game["white"]["rating"]), ("Morphy", 2690))
        self.assertEqual(game["result"], "1-0")
        pgn = (await http(self.port, "GET", f"/api/games/{data['games'][0]}/pgn")).text
        self.assertIn('[Black "Duke & Count"]', pgn)
        self.assertIn("17. Rd8# 1-0", pgn)
        self.assertEqual((await http(self.port, "GET", "/api/games/nope")).status, 404)

    async def test_position_and_pgn_parse(self):
        res = await http(self.port, "POST", "/api/position", {"moves": ["e4", "e7e5", "Nf3"]})
        info = res.json()
        self.assertEqual(info["moves"], ["e2e4", "e7e5", "g1f3"])
        self.assertEqual(info["san"], ["e4", "e5", "Nf3"])
        self.assertEqual(info["turn"], "black")
        self.assertIn("b8c6", info["legal"])
        res = await http(self.port, "POST", "/api/position", {"fen": "6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1",
                                                              "moves": ["a1a8"]})
        self.assertEqual(res.json()["outcome"]["result"], "1-0")
        self.assertEqual((await http(self.port, "POST", "/api/position", {"fen": "garbage"})).status, 400)
        self.assertEqual((await http(self.port, "POST", "/api/position", {"moves": ["e5"]})).status, 400)
        parsed = (await http(self.port, "POST", "/api/pgn/parse", {"pgn": PGN})).json()
        self.assertEqual(parsed["headers"]["White"], "Morphy")
        self.assertEqual(len(parsed["moves"]), 33)

    async def test_puzzles(self):
        token, _ = await self.register("solver")
        empty = (await http(self.port, "GET", "/api/puzzles/next", token=token)).json()
        self.assertIsNone(empty["puzzle"])
        pid = self.server.db.add_puzzle("6k1/5ppp/8/8/8/8/r7/R5K1 b - - 0 1", "a2a3 a1a3 g8f8 a3a8", 1500,
                                        "test", themes="mateIn2 short")
        puzzle = (await http(self.port, "GET", "/api/puzzles/next", token=token)).json()["puzzle"]
        self.assertEqual((puzzle["id"], puzzle["setup"], puzzle["color"]), (pid, "a2a3", "white"))
        step = (await http(self.port, "POST", f"/api/puzzles/{pid}/check", {"moves": ["a1a3"]}, token=token)).json()
        self.assertEqual(step, {"status": "continue", "reply": "g8f8"})
        done = (await http(self.port, "POST", f"/api/puzzles/{pid}/check", {"moves": ["a1a3", "a3a8"]},
                           token=token)).json()
        self.assertEqual(done["status"], "win")
        self.assertGreater(done["ratingDiff"], 0)
        again = (await http(self.port, "GET", "/api/puzzles/next", token=token)).json()
        self.assertIsNone(again["puzzle"])  # solved puzzles are not offered again
        self.assertEqual((await http(self.port, "POST", "/api/puzzles/999/check", {"moves": []})).status, 404)

    async def test_puzzle_hint_and_solution(self):
        token, _ = await self.register("solver")
        first = self.server.db.add_puzzle("6k1/5ppp/8/8/8/8/r7/R5K1 b - - 0 1", "a2a3 a1a3 g8f8 a3a8", 1500, "test")
        second = self.server.db.add_puzzle("6k1/5ppp/8/8/8/8/r7/R5K1 b - - 0 1", "a2a3 a1a3 g8f8 a3a8", 1500, "test",
                                           ext_id="second")
        hint = (await http(self.port, "POST", f"/api/puzzles/{first}/hint", {"moves": []}, token=token)).json()
        self.assertEqual(hint, {"square": "a1"})
        hint2 = (await http(self.port, "POST", f"/api/puzzles/{first}/hint", {"moves": ["a1a3"]}, token=token)).json()
        self.assertEqual(hint2, {"square": "a3"})
        done = (await http(self.port, "POST", f"/api/puzzles/{first}/check", {"moves": ["a1a3", "a3a8"]},
                           token=token)).json()
        self.assertEqual(done["status"], "win")
        self.assertNotIn("ratingDiff", done)      # a hint makes the puzzle unrated
        gave_up = (await http(self.port, "POST", f"/api/puzzles/{second}/solution", {}, token=token)).json()
        self.assertEqual(gave_up["solution"], ["a1a3", "g8f8", "a3a8"])
        self.assertLess(gave_up["ratingDiff"], 0)  # giving up counts as a loss
        bad = await http(self.port, "POST", f"/api/puzzles/{first}/hint", {"moves": ["h1h2"]}, token=token)
        self.assertEqual(bad.status, 400)

    async def test_analysis_creates_mistake_puzzles(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob", tc="5+0")
        await self.play(game["id"], [a, b], FOOLS_MATE)
        await self.game_end(a, game["id"])
        res = await http(self.port, "POST", f"/api/games/{game['id']}/analysis", {}, token=ta)
        self.assertEqual(res.json()["status"], "running")
        done = await a.expect("analysis", timeout=60)
        analysis = done["analysis"]
        self.assertEqual(len(analysis["evals"]), len(FOOLS_MATE) + 1)
        self.assertGreaterEqual(analysis["summary"]["white"]["blunders"], 1)
        mistakes = (await http(self.port, "GET", "/api/training/mistakes", token=ta)).json()
        self.assertTrue(mistakes, "white's blunder should become a training position")
        pgn = (await http(self.port, "GET", f"/api/games/{game['id']}/pgn")).text
        self.assertIn("[%eval", pgn)

    async def test_live_eval(self):
        client = await self.ws()
        await client.send({"t": "analyse", "moves": ["e2e4"], "movetime": 300, "id": 7})
        final = await client.expect("evalDone", timeout=20)
        self.assertEqual(final["re"], 7)
        self.assertTrue(final["best"])
        self.assertIn("cp", final["score"])
        mate = await client.request({"t": "analyse", "moves": FOOLS_MATE})
        self.assertEqual(mate["t"], "evalDone")
        self.assertEqual(mate["outcome"]["termination"], "checkmate")

    async def test_pages_and_misc(self):
        res = await http(self.port, "GET", "/")
        self.assertEqual(res.status, 200)
        self.assertIn("text/html", res.header("content-type"))
        self.assertIn("default-src 'self'", res.header("content-security-policy"))
        self.assertEqual((await http(self.port, "GET", "/static/js/app.js")).status, 200)
        self.assertEqual((await http(self.port, "GET", "/static/../server/app.py")).status, 404)
        self.assertEqual((await http(self.port, "GET", "/api/health")).json()["ok"], True)
        self.assertEqual((await http(self.port, "POST", "/api/health", {})).status, 405)
        res = await http(self.port, "GET", "/@/alice")
        self.assertEqual(res.status, 302)
        board = (await http(self.port, "GET", "/api/leaderboard/blitz")).json()
        self.assertIsInstance(board, list)
        self.assertEqual((await http(self.port, "GET", "/api/leaderboard/nope")).status, 404)
        self.assertIn("games", (await http(self.port, "GET", "/api/stats")).json())


if __name__ == "__main__":
    unittest.main()
