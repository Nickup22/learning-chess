"""Fair play: engine-likeness signal, rating rollback and temporary matchmaking bans."""

import time
import unittest

from chesslab.core.board import BLACK, WHITE
from chesslab.server import fairplay
from chesslab.server.fairplay import ENGINE_MIN_MOVES, engine_signal, looks_like_engine
from tests.helpers import http
from tests.test_server import ServerTestCase


def review(white_acc: float, black_acc: float, plies: int = 60, book: int = 0, decided_from: int | None = None) -> dict:
    moves, evals = [], []
    for i in range(plies):
        cls = "book" if i < book else "best"
        moves.append({"class": cls, "accuracy": white_acc if i % 2 == 0 else black_acc})
        evals.append({"cp": 900 if decided_from is not None and i >= decided_from else 20})
    evals.append({"cp": 0})
    return {"moves": moves, "evals": evals}


class SignalTest(unittest.TestCase):
    def test_counts_only_own_moves(self):
        data = review(99.0, 70.0)
        self.assertEqual(engine_signal(data, WHITE), {"moves": 30, "accuracy": 99.0})
        self.assertEqual(engine_signal(data, BLACK), {"moves": 30, "accuracy": 70.0})
        self.assertTrue(looks_like_engine(engine_signal(data, WHITE)))
        self.assertFalse(looks_like_engine(engine_signal(data, BLACK)))

    def test_book_forced_and_decided_positions_do_not_count(self):
        data = review(99.0, 99.0, plies=60, book=10)
        data["moves"][10]["class"] = "forced"
        self.assertEqual(engine_signal(data, WHITE)["moves"], 24)
        # after move 30 the game is decided, so only 10 of white's moves are left: not enough to say anything
        data = review(99.0, 99.0, plies=60, book=10, decided_from=30)
        signal = engine_signal(data, WHITE)
        self.assertLess(signal["moves"], ENGINE_MIN_MOVES)
        self.assertFalse(looks_like_engine(signal))

    def test_short_or_human_games_pass(self):
        self.assertFalse(looks_like_engine(engine_signal(review(100.0, 100.0, plies=30), WHITE)))
        self.assertFalse(looks_like_engine(engine_signal(review(95.0, 60.0), WHITE)))
        self.assertFalse(looks_like_engine(engine_signal({}, WHITE)))


class FairPlayServerTest(ServerTestCase):
    async def cookie(self) -> str:
        res = await http(self.port, "GET", "/")
        return next(c for c in res.headers["set-cookie"] if c.startswith("chesslab_device=")).split(";")[0]

    async def register_on(self, name: str, cookie: str) -> str:
        res = await http(self.port, "POST", "/api/register", {"username": name, "password": "secret1"},
                         headers={"Cookie": cookie})
        self.assertEqual(res.status, 201, res.text)
        return res.json()["token"]

    async def rated_win(self, winner, loser, loser_name: str, winner_white: bool = True) -> dict:
        """The winner challenges as white, two moves are played and the loser resigns."""
        white, black = (winner, loser) if winner_white else (loser, winner)
        game = await self.start_game(white, black, loser_name, tc="5+0", rated=True)
        await self.play(game["id"], [white, black], ["e2e4", "e7e5"])
        await loser.send({"t": "resign", "game": game["id"]})
        await self.game_end(winner, game["id"])
        return await self.game_end(loser, game["id"])

    def rating(self, name: str) -> dict:
        uid = self.server.db.get_user_by_name(name)["id"]
        return self.server.db.get_rating(uid, "blitz")

    async def test_same_device_games_are_taken_back_and_repeated_gains_bring_a_ban(self):
        admin, _ = await self.register("boss")
        cookie = await self.cookie()
        tm, ts = await self.register_on("main", cookie), await self.register_on("smurf", cookie)
        m, s = await self.ws(tm), await self.ws(ts)
        end = await self.rated_win(m, s, "smurf")
        self.assertTrue(end["voided"])
        self.assertIsNone(end["ratingDiff"])
        await m.expect("gameVoided")
        r = self.rating("main")
        self.assertLess(abs(r["rating"] - 1500), 1)
        self.assertEqual((r["games"], r["wins"]), (0, 0))
        row = self.server.db.get_game(end["game"])
        self.assertEqual((row["rated"], row["white_diff"]), (0, None))
        games = (await http(self.port, "GET", "/api/users/main/games")).json()
        self.assertTrue(games[0]["voided"])
        self.assertTrue((await http(self.port, "GET", f"/api/games/{end['game']}")).json()["voided"])

        for _ in range(fairplay.SAME_DEVICE_LIMIT - 1):
            await self.rated_win(m, s, "smurf")
        ban = (await m.expect("matchmakingBan"))["ban"]
        self.assertEqual(ban["reason"], "same_device")
        self.assertAlmostEqual(ban["until"] / 1000, time.time() + fairplay.BAN_FIRST, delta=60)
        me = (await http(self.port, "GET", "/api/me", token=tm)).json()["user"]
        self.assertEqual(me["matchmakingBan"]["reason"], "same_device")
        self.assertIsNone((await http(self.port, "GET", "/api/me", token=ts)).json()["user"]["matchmakingBan"])

        err = await m.request({"t": "seek", "tc": "5+0", "rated": False})
        self.assertEqual(err["code"], "matchmaking_banned")
        err = await m.request({"t": "challenge", "to": "smurf", "tc": "5+0", "rated": True})
        self.assertEqual(err["code"], "matchmaking_banned")
        ok = await m.request({"t": "challenge", "to": "smurf", "tc": "5+0", "rated": False})
        self.assertEqual(ok["t"], "challengeSent")       # casual games with friends stay open
        await m.request({"t": "cancelChallenge", "challenge": ok["challenge"]["id"]})

        dossier = (await http(self.port, "GET", "/api/admin/people/main", token=admin)).json()
        self.assertEqual(dossier["fairPlay"]["ban"]["reason"], "same_device")
        self.assertEqual(len([f for f in dossier["fairPlay"]["flags"] if f["kind"] == "same_device"]), 3)
        listing = (await http(self.port, "GET", "/api/admin/fairplay", token=admin)).json()
        self.assertEqual([b["user"] for b in listing["bans"]], ["main"])
        self.assertEqual((await http(self.port, "DELETE", "/api/admin/users/main/matchmaking-ban", token=tm)).status, 403)
        lifted = await http(self.port, "DELETE", "/api/admin/users/main/matchmaking-ban", token=admin)
        self.assertEqual(lifted.json(), {"lifted": 1})
        self.assertIsNone((await m.expect("matchmakingBan"))["ban"])
        added = await m.request({"t": "seek", "tc": "5+0", "rated": False})
        self.assertEqual(added["t"], "seekAdded")

    async def test_engine_flags_roll_back_and_ban(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        first = await self.rated_win(a, b, "bob")
        second = await self.rated_win(a, b, "bob")
        self.assertFalse(first["voided"])
        self.assertGreater(self.rating("alice")["rating"], 1500)
        await self.server.fairplay.on_analysis(first["game"], review(99.0, 80.0))
        self.assertEqual(self.server.db.get_game(first["game"])["rated"], 1)   # one great game proves nothing
        await self.server.fairplay.on_analysis(first["game"], review(99.0, 80.0))  # the same game counts once
        self.assertEqual(len(self.server.db.flags(kind="engine")), 1)
        await self.server.fairplay.on_analysis(second["game"], review(98.5, 80.0))
        for gid in (first["game"], second["game"]):
            self.assertEqual(self.server.db.get_game(gid)["rated"], 0)
        r = self.rating("alice")
        self.assertLess(abs(r["rating"] - 1500), 2)
        self.assertEqual(r["games"], 0)
        self.assertEqual(self.rating("bob")["games"], 0)
        ban = (await a.expect("matchmakingBan"))["ban"]
        self.assertEqual(ban["reason"], "engine")
        self.assertIsNotNone(self.server.fairplay.active_ban(self.server.db.get_user_by_name("alice")["id"]))
        self.assertIsNone(self.server.fairplay.active_ban(self.server.db.get_user_by_name("bob")["id"]))
        # bob cannot get a rated game against a banned player either
        err = await b.request({"t": "challenge", "to": "alice", "tc": "5+0", "rated": True})
        self.assertEqual(err["code"], "opponent_matchmaking_banned")

    async def test_losers_are_not_checked(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        games = [await self.rated_win(a, b, "bob") for _ in range(2)]
        for g in games:
            await self.server.fairplay.on_analysis(g["game"], review(60.0, 99.5))   # bob lost both
        self.assertEqual(self.server.db.flags(), [])

    async def test_repeat_ban_is_longer_and_admin_ban_and_void(self):
        admin, _ = await self.register("boss")
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        uid = self.server.db.get_user_by_name("alice")["id"]
        self.assertEqual(self.server.fairplay.ban_length(uid, time.time()), fairplay.BAN_FIRST)
        res = await http(self.port, "POST", "/api/admin/users/alice/matchmaking-ban", {"hours": 2, "reason": "test"},
                         token=admin)
        self.assertEqual(res.status, 200, res.text)
        self.assertAlmostEqual(res.json()["ban"]["until"] / 1000, time.time() + 7200, delta=60)
        self.assertEqual(self.server.fairplay.ban_length(uid, time.time()), fairplay.BAN_REPEAT)
        too_long = await http(self.port, "POST", "/api/admin/users/alice/matchmaking-ban", {"hours": 100000},
                              token=admin)
        self.assertLessEqual(too_long.json()["ban"]["until"] / 1000, time.time() + fairplay.BAN_MAX + 60)
        await http(self.port, "DELETE", "/api/admin/users/alice/matchmaking-ban", token=admin)

        end = await self.rated_win(a, b, "bob")
        res = await http(self.port, "POST", f"/api/admin/games/{end['game']}/void", token=admin)
        self.assertEqual(res.json(), {"voided": True})
        res = await http(self.port, "POST", f"/api/admin/games/{end['game']}/void", token=admin)
        self.assertEqual(res.json(), {"voided": False})   # only once
        self.assertEqual(self.rating("alice")["games"], 0)

    async def test_review_queue_waits_for_an_idle_engine(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a, b = await self.ws(ta), await self.ws(tb)
        short = await self.rated_win(a, b, "bob")
        self.assertNotIn(short["game"], self.server.fairplay.review_queue)   # too short to say anything
        game = await self.rated_win(a, b, "bob")
        game["id"] = game["game"]
        self.server.db.update_game(game["id"], moves=" ".join(["e2e4"] * fairplay.AUTO_REVIEW_MIN_PLIES))
        await self.server.fairplay.on_game_end(game["id"])
        self.assertIn(game["id"], self.server.fairplay.review_queue)
        started = []
        self.server.analysis.start = lambda gid, *args: started.append(gid) or 1
        self.server.analysis.running["busy"] = object()
        self.server.fairplay.pump_reviews()
        self.assertEqual(started, [])
        del self.server.analysis.running["busy"]
        self.server.fairplay.pump_reviews()
        self.assertEqual(started, [game["id"]])


if __name__ == "__main__":
    unittest.main()
