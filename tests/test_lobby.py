import unittest

from chesslab.core.board import BLACK, WHITE
from chesslab.server.game import GameError, LiveGame, Player, TimeControl
from chesslab.server.lobby import Seek, SeekPool, assign_colors
from chesslab.server.puzzles import check_solution


class TimeControlTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(TimeControl.parse("5+3"), TimeControl(300, 3))
        self.assertEqual(TimeControl.parse("1/2+0"), TimeControl(30, 0))
        self.assertEqual(TimeControl.parse("0.5+1"), TimeControl(30, 1))
        self.assertEqual(TimeControl.parse({"base": 600, "inc": 5}), TimeControl(600, 5))
        self.assertIsNone(TimeControl.parse(None))
        self.assertIsNone(TimeControl.parse("unlimited"))
        for bad in ("5", "x+1", "0+0", "1/0+1", "999+0", {"base": "a"}):
            with self.subTest(bad=bad):
                with self.assertRaises(GameError):
                    TimeControl.parse(bad)

    def test_name_and_perf(self):
        self.assertEqual(TimeControl(30, 0).name, "½+0")
        self.assertEqual(TimeControl(300, 3).name, "5+3")
        self.assertEqual(TimeControl(60, 0).perf, "bullet")
        self.assertEqual(TimeControl(180, 2).perf, "blitz")
        self.assertEqual(TimeControl(600, 5).perf, "rapid")
        self.assertEqual(TimeControl(1800, 20).perf, "classical")


def seek(uid, rating, tc="5+3", rated=True, color="random", rating_range=None, created=0.0):
    s = Seek(uid, f"u{uid}", rating, False, TimeControl.parse(tc), rated, color, rating_range)
    s.created = created
    return s


class SeekPoolTest(unittest.TestCase):
    def test_pairs_compatible(self):
        pool = SeekPool()
        pool.add(seek(1, 1500))
        pool.add(seek(2, 1600))
        pool.add(seek(3, 1550, tc="1+0"))
        pairs = pool.find_pairs(now=0.0)
        self.assertEqual([(a.user_id, b.user_id) for a, b in pairs], [(1, 2)])
        self.assertEqual([s.user_id for s in pool.seeks.values()], [3])

    def test_rating_window_widens(self):
        pool = SeekPool()
        pool.add(seek(1, 1200))
        pool.add(seek(2, 1700))
        self.assertEqual(pool.find_pairs(now=0.0), [])
        self.assertEqual(len(pool.find_pairs(now=12.0)), 1)   # 200 + 30*12 = 560 >= 500

    def test_closest_rating_wins(self):
        pool = SeekPool()
        pool.add(seek(1, 1500, created=0))
        pool.add(seek(2, 1690, created=1))
        pool.add(seek(3, 1520, created=2))
        (a, b), = pool.find_pairs(now=2.0)
        self.assertEqual((a.user_id, b.user_id), (1, 3))

    def test_incompatible(self):
        pool = SeekPool()
        pool.add(seek(1, 1500, rated=True))
        pool.add(seek(2, 1500, rated=False))
        pool.add(seek(3, 1500, tc="10+0", color="white"))
        pool.add(seek(4, 1500, tc="10+0", color="white"))
        pool.add(seek(5, 1500, tc="15+10", rating_range=(1800, 2200)))
        pool.add(seek(6, 1500, tc="15+10"))
        self.assertEqual(pool.find_pairs(now=0.0), [])

    def test_no_self_pairing_and_limits(self):
        pool = SeekPool()
        pool.add(seek(1, 1500))
        self.assertIs(pool.add(seek(1, 1500)), next(iter(pool.seeks.values())))  # duplicate ignored
        for tc in ("1+0", "3+0", "10+0"):
            pool.add(seek(1, 1500, tc=tc))
        self.assertEqual(len(pool.seeks), 3)
        self.assertEqual(pool.find_pairs(now=0.0), [])
        self.assertTrue(pool.remove_user(1))
        self.assertEqual(pool.seeks, {})

    def test_assign_colors(self):
        self.assertTrue(assign_colors("white", "random"))
        self.assertTrue(assign_colors("random", "black"))
        self.assertFalse(assign_colors("black", "random"))
        results = {assign_colors("random", "random") for _ in range(100)}
        self.assertEqual(results, {True, False})


class LiveGameTest(unittest.TestCase):
    def make(self, tc="1+2"):
        return LiveGame("g1", Player(1, "w", 1500), Player(2, "b", 1500), TimeControl.parse(tc), True)

    def test_moves_and_turns(self):
        game = self.make()
        with self.assertRaises(GameError):
            game.make_move(BLACK, "e7e5")
        with self.assertRaises(GameError):
            game.make_move(WHITE, "e2e5")
        self.assertEqual(game.make_move(WHITE, "e4", now=100.0), ("ok", None))
        self.assertEqual(game.moves, ["e2e4"])
        self.assertEqual(game.sans, ["e4"])
        self.assertEqual(game.color_of(2), BLACK)
        self.assertIsNone(game.color_of(3))

    def test_clock_starts_after_two_plies_and_increments(self):
        game = self.make("1+2")
        game.make_move(WHITE, "e2e4", now=0.0)
        self.assertFalse(game.clock_running)
        game.make_move(BLACK, "e7e5", now=50.0)       # first moves are free
        self.assertEqual(game.clock, [60000, 60000])
        self.assertTrue(game.clock_running)
        game.make_move(WHITE, "g1f3", now=60.0)       # 10 s used, +2 s increment
        self.assertEqual(game.clock[WHITE], 52000)
        self.assertEqual(game.deadline(), 60.0 + 60.0)
        self.assertEqual(game.make_move(BLACK, "b8c6", now=200.0), ("flag", None))

    def test_first_move_deadline(self):
        game = self.make()
        self.assertIsNotNone(game.deadline())
        self.assertIsNone(LiveGame("g", Player(1, "a"), Player(2, "b"), None, False).deadline())

    def test_mate_and_pgn(self):
        game = self.make()
        outcome = None
        for i, uci in enumerate(["f2f3", "e7e5", "g2g4", "d8h4"]):
            _, outcome = game.make_move(i % 2, uci, now=float(i))
        self.assertEqual(outcome.termination, "checkmate")
        game.finish("mate", outcome.winner)
        self.assertEqual(game.result, "0-1")
        self.assertEqual(game.legal_moves(), [])
        with self.assertRaises(GameError):
            game.make_move(WHITE, "e2e4")
        self.assertEqual(len(game.clock_log), 4)
        restored = LiveGame.from_row(game.db_row(), game.white, game.black)
        self.assertEqual(restored.moves, game.moves)
        self.assertTrue(restored.board.is_checkmate())

    def test_draw_offer_cleared_by_opponent_move(self):
        game = self.make()
        game.make_move(WHITE, "e2e4", now=0.0)
        game.draw_offer = WHITE
        game.make_move(BLACK, "e7e5", now=1.0)
        self.assertIsNone(game.draw_offer)

    def test_abort_result(self):
        game = self.make()
        game.finish("aborted", None)
        self.assertEqual(game.result, "*")


class PuzzleCheckTest(unittest.TestCase):
    # Setup move (opponent's last move) then the solution: white mates with Ra8.
    ROW = {"fen": "6k1/5ppp/8/8/8/8/r7/R5K1 b - - 0 1", "moves": "a2a3 a1a3 g8f8 a3a8", "setup": 1}

    def test_solve(self):
        self.assertEqual(check_solution(self.ROW, []), {"status": "continue", "reply": None})
        self.assertEqual(check_solution(self.ROW, ["a1a3"]), {"status": "continue", "reply": "g8f8"})
        self.assertEqual(check_solution(self.ROW, ["a1a3", "a3a8"]), {"status": "win"})

    def test_wrong_move(self):
        self.assertEqual(check_solution(self.ROW, ["g1f1"]), {"status": "fail", "expected": "a1a3"})
        self.assertEqual(check_solution(self.ROW, ["zz"])["status"], "fail")

    def test_alternative_mate_is_accepted(self):
        row = {"fen": "6k1/5ppp/8/8/8/8/8/RR4K1 w - - 0 1", "moves": "a1a8", "setup": 0}
        self.assertEqual(check_solution(row, ["b1b8"]), {"status": "win"})


if __name__ == "__main__":
    unittest.main()
