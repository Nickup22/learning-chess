import asyncio
import io
import random
import time
import unittest

from chesslab.core.board import Board
from chesslab.engine.__main__ import UciLoop
from chesslab.engine.search import MAX_LEVEL, Searcher, choose_move, evaluate
from chesslab.uci import UciEngine, parse_info


class SearchTest(unittest.TestCase):
    def test_mate_in_one(self):
        board = Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1")
        move, score, pv = Searcher().search(board, depth=3)
        self.assertEqual(move.uci(), "a1a8")
        self.assertGreater(score, 20000)

    def test_mate_in_two(self):
        board = Board("r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4")
        move, _, _ = Searcher().search(board, depth=3)
        self.assertEqual(move.uci(), "h5f7")

    def test_wins_material(self):
        board = Board("4k3/8/8/3q4/8/8/3R4/3RK3 w - - 0 1")  # undefended queen on d5
        move, _, _ = Searcher().search(board, depth=3)
        self.assertEqual(move.uci(), "d2d5")

    def test_no_moves(self):
        move, score, pv = Searcher().search(Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"), depth=3)
        self.assertIsNone(move)
        self.assertEqual(score, 0)

    def test_board_is_untouched_and_limits_hold(self):
        board = Board()
        fen = board.fen()
        start = time.monotonic()
        Searcher().search(board, movetime=200)
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertEqual(board.fen(), fen)
        searcher = Searcher()
        searcher.search(board, nodes=500)
        self.assertLess(searcher.nodes, 5000)

    def test_eval_symmetry(self):
        self.assertEqual(evaluate(Board()), 0)
        b = Board("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBN1 w Qkq - 0 1")
        self.assertLess(evaluate(b), -300)  # white is a rook down, from the mover's view

    def test_levels(self):
        rng = random.Random(1)
        board = Board()
        for level in range(6):
            move, _, _ = choose_move(board, level, movetime=100, rng=rng)
            self.assertIn(move, board.legal_moves())


class UciLoopTest(unittest.TestCase):
    def run_commands(self, *commands, wait=3.0):
        out = io.StringIO()
        loop = UciLoop(out)
        for cmd in commands:
            loop.handle(cmd)
        if loop.thread is not None:
            loop.thread.join(wait)
        loop.stop()
        return out.getvalue().splitlines()

    def test_handshake(self):
        lines = self.run_commands("uci", "isready")
        self.assertIn("uciok", lines)
        self.assertIn("readyok", lines)
        self.assertTrue(any(line.startswith("option name Level") for line in lines))

    def test_go(self):
        lines = self.run_commands("position startpos moves e2e4 e7e5", "go depth 2")
        best = [line for line in lines if line.startswith("bestmove")]
        self.assertEqual(len(best), 1)
        board = Board.from_moves(["e2e4", "e7e5"])
        self.assertIn(board.parse_uci(best[0].split()[1]), board.legal_moves())

    def test_mate_from_fen(self):
        lines = self.run_commands("position fen 6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1", "go depth 3")
        self.assertIn("bestmove a1a8", lines)
        self.assertTrue(any("score mate 1" in line for line in lines))


class UciClientTest(unittest.TestCase):
    def test_parse_info(self):
        info = parse_info("info depth 12 seldepth 18 multipv 2 score cp -35 upperbound nodes 12345 nps 99 "
                          "time 120 pv e2e4 e7e5 g1f3")
        self.assertEqual((info.depth, info.multipv, info.nodes, info.time_ms), (12, 2, 12345, 120))
        self.assertEqual(info.score.cp, -35)
        self.assertEqual(info.pv, ["e2e4", "e7e5", "g1f3"])
        mate = parse_info("info depth 5 score mate -2 pv h7h8")
        self.assertEqual(mate.score.mate, -2)
        self.assertEqual(parse_info("info string hello").string, "hello")
        self.assertIsNone(parse_info("bestmove e2e4"))

    def test_builtin_engine_over_uci(self):
        async def main():
            # Full strength: the weaker levels blunder on purpose, mate in one included.
            engine = await UciEngine.start("builtin", {"Level": MAX_LEVEL})
            try:
                self.assertIn("Level", engine.options)
                result = await engine.go("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1", depth=3, timeout=20)
                self.assertEqual(result.bestmove, "a1a8")
                self.assertEqual(result.info.score.mate, 1)
                result = await engine.go(None, ["e2e4"], movetime=100, timeout=20)
                self.assertIsNotNone(result.bestmove)
            finally:
                await engine.quit()
            self.assertFalse(engine.running)

        asyncio.run(main())


if __name__ == "__main__":
    unittest.main()
