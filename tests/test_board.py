import os
import unittest

from chesslab.core.board import (BLACK, STARTING_FEN, WHITE, Board, IllegalMoveError, InvalidFenError, Move,
                                 perft)

KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"

PERFT_CASES = [
    (STARTING_FEN, [20, 400, 8902, 197281]),
    (KIWIPETE, [48, 2039, 97862]),
    ("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", [14, 191, 2812, 43238]),
    ("r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", [6, 264, 9467]),
    ("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", [44, 1486, 62379]),
    ("r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", [46, 2079, 89890]),
]


class PerftTest(unittest.TestCase):
    def test_perft(self):
        for fen, counts in PERFT_CASES:
            board = Board(fen)
            for depth, expected in enumerate(counts, 1):
                with self.subTest(fen=fen, depth=depth):
                    self.assertEqual(perft(board, depth), expected)
            self.assertEqual(board.fen(), fen, "perft must leave the board unchanged")

    @unittest.skipUnless(os.environ.get("CHESSLAB_SLOW"), "set CHESSLAB_SLOW=1 for deep perft")
    def test_perft_deep(self):
        self.assertEqual(perft(Board(KIWIPETE), 4), 4085603)
        self.assertEqual(perft(Board(), 5), 4865609)


class FenTest(unittest.TestCase):
    def test_roundtrip(self):
        for fen, _ in PERFT_CASES:
            self.assertEqual(Board(fen).fen(), fen)

    def test_short_fen(self):
        self.assertEqual(Board("8/8/8/8/8/8/8/K6k w - -").fen(), "8/8/8/8/8/8/8/K6k w - - 0 1")

    def test_invalid(self):
        bad = [
            "", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP w KQkq - 0 1",
            "rnbqkbnr/pppppppp/9/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR x KQkq - 0 1",
            "8/8/8/8/8/8/8/K7 w - - 0 1",                       # no black king
            "k7/8/8/8/8/8/8/KK6 w - - 0 1",                     # two white kings
            "P6k/8/8/8/8/8/8/K7 w - - 0 1",                     # pawn on last rank
            "k6R/8/8/8/8/8/8/K7 w - - 0 1",                     # side not to move is in check
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - a 1",
        ]
        for fen in bad:
            with self.subTest(fen=fen):
                with self.assertRaises(InvalidFenError):
                    Board(fen)

    def test_castling_rights_are_cleaned(self):
        board = Board("r3k3/8/8/8/8/8/8/4K2R w KQkq - 0 1")
        self.assertEqual(board.fen().split()[2], "Kq")

    def test_ep_only_when_capturable(self):
        board = Board()
        board.push_uci("e2e4")
        self.assertEqual(board.fen().split()[3], "-")
        board = Board("rnbqkbnr/ppp1pppp/8/8/3p4/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1")
        board.push_uci("e2e4")
        self.assertEqual(board.fen().split()[3], "e3")


class MoveTest(unittest.TestCase):
    def test_push_pop_restores_state(self):
        board = Board(KIWIPETE)
        fen, h = board.fen(), board.hash
        for move in board.legal_moves():
            board.push(move)
            self.assertEqual(board.hash, board._compute_hash(), move.uci())
            board.pop()
            self.assertEqual(board.fen(), fen)
            self.assertEqual(board.hash, h)

    def test_uci_parsing(self):
        board = Board()
        self.assertEqual(board.parse_uci("g1f3"), Move.from_uci("g1f3"))
        with self.assertRaises(IllegalMoveError):
            board.parse_uci("e2e5")
        with self.assertRaises(IllegalMoveError):
            board.parse_uci("zz")

    def test_castling_as_king_takes_rook(self):
        board = Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        self.assertEqual(board.parse_uci("e1h1").uci(), "e1g1")
        self.assertEqual(board.parse_uci("e1a1").uci(), "e1c1")

    def test_san(self):
        cases = [
            (STARTING_FEN, "g1f3", "Nf3"),
            ("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1", "e1g1", "O-O"),
            ("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1", "e1c1", "O-O-O"),
            ("4k3/8/8/8/8/8/4K3/R6R w - - 0 1", "a1d1", "Rad1"),        # file disambiguation
            ("4k3/R7/8/8/8/8/8/R3K3 w Q - 0 1", "a1a4", "R1a4"),          # rank disambiguation
            ("4k3/8/8/8/1Q5Q/8/8/K6Q w - - 0 1", "h4e1", "Qh4e1+"),       # full square
            ("4k3/1P6/8/8/8/8/8/4K3 w - - 0 1", "b7b8q", "b8=Q+"),
            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5d6", "exd6"),
            ("rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2", "d8h4", "Qh4#"),
        ]
        for fen, uci, san in cases:
            with self.subTest(san=san):
                board = Board(fen)
                move = board.parse_uci(uci)
                self.assertEqual(board.san(move), san)
                self.assertEqual(board.parse_san(san), move)

    def test_san_variants(self):
        board = Board()
        self.assertEqual(board.parse_san("Nf3").uci(), "g1f3")
        self.assertEqual(board.parse_san("Ng1f3").uci(), "g1f3")
        self.assertEqual(board.parse_san("e4!?").uci(), "e2e4")
        board = Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        self.assertEqual(board.parse_san("0-0").uci(), "e1g1")
        board = Board("4k3/1P6/8/8/8/8/8/4K3 w - - 0 1")
        self.assertEqual(board.parse_san("b8N").uci(), "b7b8n")
        with self.assertRaises(IllegalMoveError):
            Board().parse_san("Ke2")
        self.assertEqual(Board("4k3/8/8/8/8/8/8/R2K3R w - - 0 1").parse_san("Rh2").uci(), "h1h2")

    def test_ambiguous_san(self):
        board = Board("4k3/8/8/8/8/8/4K3/R6R w - - 0 1")
        with self.assertRaises(IllegalMoveError):
            board.parse_san("Rd1")
        self.assertEqual(board.parse_san("Rad1").uci(), "a1d1")


class OutcomeTest(unittest.TestCase):
    def test_checkmate(self):
        board = Board.from_moves(["f2f3", "e7e5", "g2g4", "d8h4"])
        outcome = board.outcome()
        self.assertEqual((outcome.termination, outcome.result), ("checkmate", "0-1"))
        self.assertTrue(board.is_checkmate())

    def test_stalemate(self):
        board = Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
        self.assertEqual(board.outcome().termination, "stalemate")

    def test_insufficient(self):
        for fen, expected in [
            ("8/8/8/8/8/8/8/K6k w - - 0 1", True),
            ("8/8/8/8/8/8/8/KN5k w - - 0 1", True),
            ("8/8/8/8/8/8/8/KB5k w - - 0 1", True),
            ("8/8/8/8/8/8/8/KB4bk w - - 0 1", False),   # bishops on different colors
            ("8/8/8/8/8/8/8/KB3b1k w - - 0 1", True),   # bishops on the same color
            ("8/8/8/8/8/8/8/KNN4k w - - 0 1", False),
            ("8/8/8/8/8/8/P7/K6k w - - 0 1", False),
        ]:
            with self.subTest(fen=fen):
                self.assertEqual(Board(fen).is_insufficient_material(), expected)

    def test_mating_material_for_timeout(self):
        board = Board("8/8/8/8/8/8/8/KN5k w - - 0 1")
        self.assertFalse(board.has_mating_material(WHITE))
        self.assertFalse(board.has_mating_material(BLACK))
        board = Board("8/8/8/8/8/8/p7/KN5k w - - 0 1")
        self.assertTrue(board.has_mating_material(WHITE))   # helpmate possible
        self.assertTrue(board.has_mating_material(BLACK))

    def test_threefold_repetition(self):
        board = Board()
        for _ in range(2):
            for uci in ("g1f3", "g8f6", "f3g1", "f6g8"):
                self.assertIsNone(board.outcome())
                board.push_uci(uci)
        self.assertEqual(board.repetition_count(), 3)
        self.assertEqual(board.outcome().termination, "repetition")
        self.assertIsNone(board.outcome(claim_draw=False))

    def test_fifty_moves(self):
        board = Board("8/8/8/4k3/8/8/2R5/4K3 w - - 99 80")
        board.push_uci("c2c3")
        self.assertEqual(board.outcome().termination, "fifty")


if __name__ == "__main__":
    unittest.main()
