"""Correspondence (заочные) games: days per move, wall-clock deadlines that survive a restart."""

import asyncio
import time
import unittest
from unittest import mock

from chesslab.server import game as game_mod
from chesslab.server.db import MIGRATIONS, Database
from chesslab.server.game import (CORRESPONDENCE_RESTART_GRACE, DAY, GameError, LiveGame, Player, TimeControl,
                                  tc_from_row)
from tests.helpers import http
from tests.test_server import FOOLS_MATE, ServerTestCase


class FakeWall:
    """Replaces game.wall_time: the real time plus an offset the test moves forward."""

    def __init__(self):
        self.offset = 0.0
        self.patcher = mock.patch.object(game_mod, "wall_time", lambda: time.time() + self.offset)

    def __enter__(self):
        self.patcher.start()
        return self

    def __exit__(self, *exc):
        self.patcher.stop()

    def now(self) -> float:
        return time.time() + self.offset


class ParseTest(unittest.TestCase):
    def test_days_per_move(self):
        for value in ("3d", " 3D ", {"days": 3}, {"days": "3"}, "correspondence"):
            with self.subTest(value=value):
                self.assertEqual(TimeControl.parse(value), TimeControl(0, 0, 3))
        for days in (1, 3, 7, 14):
            tc = TimeControl.parse(f"{days}d")
            self.assertEqual((tc.days, tc.name, tc.perf, tc.correspondence), (days, f"{days}d", "correspondence", True))
        self.assertEqual(TimeControl.parse("7d").to_json(), {"base": 0, "inc": 0, "name": "7d", "days": 7})
        self.assertEqual(TimeControl.parse("3d").pgn, "1/259200")
        for bad in ("2d", "15d", "0d", {"days": 30}, {"days": "x"}, {"days": True}, {"days": None}, "d"):
            with self.subTest(bad=bad):
                with self.assertRaises(GameError):
                    TimeControl.parse(bad)

    def test_live_controls_unchanged(self):
        self.assertEqual(TimeControl.parse("5+3"), TimeControl(300, 3))
        self.assertEqual(TimeControl.parse({"base": 600, "inc": 5}), TimeControl(600, 5))
        self.assertNotIn("days", TimeControl(300, 3).to_json())
        self.assertFalse(TimeControl(300, 3).correspondence)
        self.assertIsNone(TimeControl.parse("-"))
        self.assertLess(TimeControl(1800, 30).sort_key, TimeControl.parse("1d").sort_key)

    def test_stored_rows(self):
        self.assertEqual(tc_from_row({"tc_base": None, "tc_inc": None, "tc_days": 7}), TimeControl(0, 0, 7))
        self.assertEqual(tc_from_row({"tc_base": 300, "tc_inc": 3, "tc_days": None}), TimeControl(300, 3))
        self.assertIsNone(tc_from_row({"tc_base": None, "tc_inc": None, "tc_days": None}))


class LiveGameTest(unittest.TestCase):
    def game(self, days=3):
        return LiveGame("g1", Player(1, "w", 1500), Player(2, "b", 1500), TimeControl.parse(f"{days}d"), True)

    def test_no_clock_and_deadline_reset_on_move(self):
        with FakeWall() as wall:
            g = self.game()
            self.assertIsNone(g.clock)
            self.assertIsNone(g.clock_json())
            self.assertEqual(g.perf, "correspondence")
            self.assertAlmostEqual(g.move_deadline, wall.now() + 3 * DAY, delta=5)
            wall.offset = 2 * DAY
            self.assertEqual(g.make_move(0, "e2e4")[0], "ok")
            self.assertAlmostEqual(g.move_deadline, wall.now() + 3 * DAY, delta=5)
            self.assertEqual(g.to_json()["deadline"], int(g.move_deadline * 1000))
            self.assertIsNone(g.to_json()["clock"])
            row = g.db_row()
            self.assertEqual((row["tc_base"], row["tc_inc"], row["tc_days"]), (None, None, 3))
            self.assertEqual(row["deadline"], g.move_deadline)

    def test_overdue_move_flags(self):
        with FakeWall() as wall:
            g = self.game(days=1)
            g.make_move(0, "e2e4")
            g.make_move(1, "e7e5")
            self.assertFalse(g.overdue())
            wall.offset = DAY + 60
            self.assertTrue(g.overdue())
            self.assertLess(g.deadline(), time.monotonic())
            self.assertEqual(g.make_move(0, "g1f3"), ("flag", None))
            self.assertEqual(g.ply, 2)

    def test_restart_grace(self):
        with FakeWall() as wall:
            g = self.game(days=1)
            self.assertFalse(g.ensure_time_left(CORRESPONDENCE_RESTART_GRACE))
            wall.offset = 5 * DAY
            self.assertTrue(g.ensure_time_left(CORRESPONDENCE_RESTART_GRACE))
            self.assertAlmostEqual(g.move_deadline, wall.now() + CORRESPONDENCE_RESTART_GRACE, delta=5)
            live = LiveGame("g2", Player(1, "w"), Player(2, "b"), TimeControl(300, 0), False)
            self.assertFalse(live.ensure_time_left(CORRESPONDENCE_RESTART_GRACE))
            self.assertIsNone(live.to_json()["deadline"])

    def test_migration_is_additive(self):
        db = Database(":memory:")
        cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(games)")}
        self.assertTrue({"tc_days", "deadline"} <= cols)
        self.assertEqual(db.conn.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
        db.close()


class CorrespondenceServerTest(ServerTestCase):
    async def asyncSetUp(self):
        self.wall = FakeWall().__enter__()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.wall.__exit__()

    async def two_players(self, a_name="alice", b_name="bob"):
        ta, _ = await self.register(a_name)
        tb, _ = await self.register(b_name)
        return ta, tb, await self.ws(ta), await self.ws(tb)

    def expire(self, game_id: str, days: float) -> None:
        """Jump the wall clock forward and let the game's timer look at it now."""
        self.wall.offset += days * DAY
        self.server._schedule(self.server.games[game_id])

    async def test_rated_game_deadlines_and_timeout(self):
        _, tb, a, b = await self.two_players()
        game = await self.start_game(a, b, "bob", tc={"days": 3}, rated=True)
        self.assertEqual((game["tc"]["days"], game["perf"], game["rated"], game["clock"]),
                         (3, "correspondence", True, None))
        self.assertAlmostEqual(game["deadline"] / 1000, self.wall.now() + 3 * DAY, delta=5)

        # Each move gives the opponent the full three days again.
        self.wall.offset += 2 * DAY
        await a.send({"t": "move", "game": game["id"], "move": "e2e4"})
        move = await b.expect("gameMove")
        self.assertAlmostEqual(move["deadline"] / 1000, self.wall.now() + 3 * DAY, delta=5)
        self.assertIsNone(move["clock"])
        stored = self.server.db.get_game(game["id"])
        self.assertAlmostEqual(stored["deadline"], self.wall.now() + 3 * DAY, delta=5)
        await b.send({"t": "move", "game": game["id"], "move": "e7e5"})
        await a.expect("gameMove", pred=lambda m: m["ply"] == 2)

        # A timer days away is one call_later, re-armed at most hourly: no busy loop.
        handle = self.server.timers[game["id"]]
        self.assertLessEqual(handle.when() - asyncio.get_running_loop().time(), 3600.5)

        # Nobody touches the game for more than three days: white, to move, loses on time.
        self.expire(game["id"], 3.1)
        end = await self.game_end(b, game["id"])
        self.assertEqual((end["status"], end["result"], end["winner"]), ("timeout", "0-1", "black"))
        self.assertGreater(end["ratingDiff"]["black"], 0)
        user = (await http(self.port, "GET", "/api/users/bob")).json()
        self.assertEqual(user["ratings"]["correspondence"]["wins"], 1)
        self.assertGreater(user["ratings"]["correspondence"]["rating"], 1500)
        games = (await http(self.port, "GET", "/api/users/bob/games")).json()
        self.assertEqual(games[0]["tc"], "3d")
        pgn = (await http(self.port, "GET", f"/api/games/{game['id']}/pgn")).text
        self.assertIn('[TimeControl "1/259200"]', pgn)
        self.assertNotIn("%clk", pgn)
        finished = (await http(self.port, "GET", f"/api/games/{game['id']}")).json()
        self.assertEqual((finished["tc"]["days"], finished["clock"], finished["deadline"]), (3, None, None))

        # A rematch keeps the days per move.
        sent = await a.request({"t": "rematch", "game": game["id"]})
        self.assertEqual(sent["challenge"]["tc"]["days"], 3)

    async def test_no_first_move_aborts(self):
        _, _, a, b = await self.two_players()
        game = await self.start_game(a, b, "bob", tc="1d", rated=True)
        await self.play(game["id"], [a, b], ["d2d4"])
        self.expire(game["id"], 1.1)
        end = await self.game_end(a, game["id"])
        self.assertEqual(end["status"], "aborted")
        self.assertIsNone(end["ratingDiff"])

    async def test_late_move_loses(self):
        _, _, a, b = await self.two_players()
        game = await self.start_game(a, b, "bob", tc="1d")
        await self.play(game["id"], [a, b], ["e2e4", "e7e5"])
        self.wall.offset += 2 * DAY   # the timer has not fired yet, the move comes too late
        await a.send({"t": "move", "game": game["id"], "move": "g1f3"})
        end = await self.game_end(b, game["id"])
        self.assertEqual((end["status"], end["winner"]), ("timeout", "black"))

    async def test_draw_resign_takeback_still_work(self):
        _, _, a, b = await self.two_players()
        game = await self.start_game(a, b, "bob", tc="7d")
        await self.play(game["id"], [a, b], ["e2e4", "e7e5", "g1f3"])
        await a.send({"t": "takeback", "game": game["id"]})
        await b.expect("takebackOffer")
        self.wall.offset += DAY
        await b.send({"t": "takeback", "game": game["id"], "accept": True})
        state = (await a.expect("takeback"))["state"]
        self.assertEqual(state["moves"], ["e2e4", "e7e5"])
        self.assertAlmostEqual(state["deadline"] / 1000, self.wall.now() + 7 * DAY, delta=5)
        await a.send({"t": "draw", "game": game["id"], "offer": True})
        await b.expect("drawOffer")
        await b.send({"t": "draw", "game": game["id"], "offer": False})
        await a.expect("drawDeclined")
        await b.send({"t": "resign", "game": game["id"]})
        end = await self.game_end(a, game["id"])
        self.assertEqual((end["status"], end["winner"]), ("resign", "white"))

    async def test_survives_restart(self):
        ta, tb, a, b = await self.two_players()
        game = await self.start_game(a, b, "bob", tc={"days": 3}, rated=True)
        await self.play(game["id"], [a, b], ["e2e4", "c7c5", "g1f3"])
        deadline = self.server.games[game["id"]].move_deadline
        # A second game whose deadline passes while the server is down.
        other = await self.start_game(a, b, "bob", tc="1d")
        await self.play(other["id"], [a, b], ["d2d4", "d7d5"])
        for client in self.clients:
            await client.close()
        self.clients.clear()
        await self.server.stop()

        self.wall.offset += 1.5 * DAY
        self.server = await self.start_server()
        restored = self.server.games[game["id"]]
        self.assertEqual(restored.move_deadline, deadline)
        self.assertEqual(restored.tc, TimeControl(0, 0, 3))
        self.assertIsNone(restored.clock)
        late = self.server.games[other["id"]]   # still on: white gets the restart grace
        self.assertAlmostEqual(late.move_deadline, self.wall.now() + CORRESPONDENCE_RESTART_GRACE, delta=5)
        self.assertAlmostEqual(self.server.db.get_game(other["id"])["deadline"], late.move_deadline, delta=1)

        b = await self.ws(tb, welcome=False)
        await b.expect("welcome")
        ongoing = {g["id"]: g for g in (await b.expect("ongoing"))["games"]}
        self.assertEqual(set(ongoing), {game["id"], other["id"]})
        self.assertEqual(ongoing[game["id"]]["deadline"], int(deadline * 1000))
        await b.send({"t": "move", "game": game["id"], "move": "d7d6"})
        move = await b.expect("gameMove")
        self.assertAlmostEqual(move["deadline"] / 1000, self.wall.now() + 3 * DAY, delta=5)

        # The deadline still holds after the restart.
        self.expire(game["id"], 3.1)
        end = await self.game_end(b, game["id"])
        self.assertEqual((end["status"], end["winner"]), ("timeout", "black"))
        self.assertIsNotNone(end["ratingDiff"])

    async def test_several_games_at_once(self):
        ta, tb, a, b = await self.two_players()
        tc_, _ = await self.register("carol")
        c = await self.ws(tc_)
        g1 = await self.start_game(a, b, "bob", tc="3d", rated=True)
        g2 = await self.start_game(a, c, "carol", tc="14d", rated=True)
        g3 = await self.start_game(b, c, "carol", tc="1d")
        live = await self.start_game(a, b, "bob", tc="5+3", rated=True)   # and a live game alongside
        ids = [g1["id"], g2["id"], g3["id"], live["id"]]
        self.assertEqual(set(ids) - set(self.server.games), set())
        await self.play(g1["id"], [a, b], ["e2e4", "e7e5"])
        await self.play(g2["id"], [a, c], ["d2d4"])
        await self.play(live["id"], [a, b], ["c2c4", "c7c5"])
        await self.play(g3["id"], [b, c], ["g2g3"])
        mine = (await http(self.port, "GET", "/api/users/alice")).json()["playing"]
        self.assertEqual(set(mine), {g1["id"], g2["id"], live["id"]})
        # The live game ending does not touch the correspondence ones.
        await a.send({"t": "resign", "game": live["id"]})
        await self.game_end(a, live["id"])
        self.assertEqual({g1["id"], g2["id"], g3["id"]} - set(self.server.games), set())
        # Correspondence games are not shown on TV / in the lobby's "now playing".
        live_list = (await http(self.port, "GET", "/api/live")).json()
        self.assertEqual([g for g in live_list if g["id"] in (g1["id"], g2["id"], g3["id"])], [])

    async def test_lobby_seek(self):
        _, _, a, b = await self.two_players()
        await a.request({"t": "seek", "tc": "3d", "rated": True})
        lobby = await b.request({"t": "subscribe", "room": "lobby"})
        self.assertEqual(lobby["seeks"][0]["tc"]["days"], 3)
        await b.send({"t": "seek", "tc": {"days": 3}, "rated": True})
        game = (await a.expect("gameStart"))["game"]
        self.assertEqual((game["perf"], game["rated"], game["tc"]["days"]), ("correspondence", True, 3))

    async def test_refusals(self):
        ta, _, a, _ = await self.two_players()
        bad = await a.request({"t": "challenge", "to": "bob", "tc": "5d"})
        self.assertEqual(bad["code"], "bad_time_control")
        res = await a.request({"t": "challenge", "to": "ChessLab", "tc": "3d"})
        self.assertEqual(res["code"], "bot_no_correspondence")
        res = await http(self.port, "POST", "/api/tournaments", {"name": "x", "kind": "roundrobin", "tc": "3d"},
                         token=ta)
        self.assertEqual(res.status, 400, res.text)

    async def test_full_game_ends_normally(self):
        _, _, a, b = await self.two_players()
        game = await self.start_game(a, b, "bob", tc="3d", rated=True)
        await self.play(game["id"], [a, b], FOOLS_MATE)
        end = await self.game_end(a, game["id"])
        self.assertEqual((end["status"], end["winner"]), ("mate", "black"))
        self.assertNotIn(game["id"], self.server.timers)


if __name__ == "__main__":
    unittest.main()
