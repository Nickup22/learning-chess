"""End-to-end tests: a real ChessServer on a random port, driven over HTTP and WebSocket."""

import asyncio
import os
import tempfile
import unittest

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
                             ({"username": "RandomBot", "password": "secret1"}, 409)]:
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
        self.assertIsNone((await anon.expect("welcome"))["user"])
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
        self.assertIn("RandomBot", [bot["name"] for bot in bots])
        await h.send({"t": "challenge", "to": "RandomBot", "tc": "5+0", "color": "white"})
        game = (await h.expect("gameStart"))["game"]
        self.assertEqual(game["black"]["name"], "RandomBot")
        await h.send({"t": "move", "game": game["id"], "move": "e2e4"})
        reply = await h.expect("gameMove", timeout=20, pred=lambda m: m["ply"] == 2)
        self.assertEqual(reply["turn"], "white")
        self.assertTrue(reply["legal"])
        await h.send({"t": "draw", "game": game["id"]})
        await h.expect("drawDeclined", timeout=20)  # bots decline early draws
        await h.send({"t": "resign", "game": game["id"]})
        self.assertEqual((await self.game_end(h, game["id"]))["result"], "0-1")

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
