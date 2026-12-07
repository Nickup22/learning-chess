import unittest

from chesslab.core.board import STARTING_FEN
from chesslab.core.pgn import (PgnError, format_clock, game_from_moves, parse_clock, parse_eval, read_game,
                               read_games, write_pgn)

SAMPLE = """
[Event "Casual game"]
[Site "?"]
[Date "2024.01.01"]
[Round "-"]
[White "Alice \\"the bold\\""]
[Black "Bob"]
[Result "1-0"]

1. e4 {[%clk 0:05:00]} e5 $2 {[%eval 0.3]} 2. Bc4 (2. Nf3 Nc6 (2... d6) 3. Bb5) Nc6
3. Qh5 Nf6?? 4. Qxf7# 1-0

[Event "Second"]
[Result "*"]

1. d4 d5 *
"""


class ReadTest(unittest.TestCase):
    def test_read_sample(self):
        games = list(read_games(SAMPLE))
        self.assertEqual(len(games), 2)
        game = games[0]
        self.assertEqual(game.headers["White"], 'Alice "the bold"')
        self.assertEqual(game.san_moves(), ["e4", "e5", "Bc4", "Nc6", "Qh5", "Nf6", "Qxf7#"])
        self.assertEqual(game.result, "1-0")
        self.assertEqual(parse_clock(game.comments[1]), 300000)
        self.assertEqual(parse_eval(game.comments[2]), ("cp", 30))
        self.assertEqual(game.nags[2], [2])
        self.assertTrue(game.board().is_checkmate())
        self.assertEqual(games[1].uci_moves(), ["d2d4", "d7d5"])

    def test_illegal_move_is_reported(self):
        text = '[Event "x"]\n\n1. e4 e5 2. Ke3 *\n\n[Event "y"]\n\n1. d4 *\n'
        items = list(read_games(text))
        self.assertIsInstance(items[0], PgnError)
        self.assertEqual(items[1].uci_moves(), ["d2d4"])
        with self.assertRaises(PgnError):
            read_game(text)

    def test_fen_header(self):
        fen = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"
        game = read_game(f'[SetUp "1"]\n[FEN "{fen}"]\n\n1. e4 Kd7 *')
        self.assertEqual(game.initial_fen, fen)
        self.assertEqual(game.uci_moves(), ["e2e4", "e8d7"])

    def test_bare_movetext(self):
        game = read_game("1.e4 e5 2.Nf3 Nc6 3.Bb5 a6")
        self.assertEqual(len(game.moves), 6)

    def test_empty(self):
        with self.assertRaises(PgnError):
            read_game("")


class WriteTest(unittest.TestCase):
    def test_roundtrip(self):
        game = read_game(SAMPLE)
        text = write_pgn(game)
        again = read_game(text)
        self.assertEqual(again.uci_moves(), game.uci_moves())
        self.assertEqual(again.headers["White"], game.headers["White"])
        self.assertEqual(again.comments, game.comments)
        self.assertIn("1. e4 {[%clk 0:05:00]} 1... e5 $2", text)
        self.assertIn('[White "Alice \\"the bold\\""]', text)

    def test_black_to_move_start(self):
        fen = "4k3/8/8/8/8/8/4P3/4K3 b - - 0 7"
        game = game_from_moves(["e8d7", "e2e4"], {"Result": "*"}, fen=fen)
        text = game.to_pgn()
        self.assertIn('[FEN "%s"]' % fen, text)
        self.assertIn("7... Kd7 8. e4 *", text)
        self.assertEqual(read_game(text).uci_moves(), ["e8d7", "e2e4"])

    def test_seven_tag_roster_order(self):
        text = game_from_moves(["e4"]).to_pgn()
        tags = [line.split()[0][1:] for line in text.splitlines() if line.startswith("[")]
        self.assertEqual(tags[:7], ["Event", "Site", "Date", "Round", "White", "Black", "Result"])
        self.assertNotIn("FEN", text)
        self.assertEqual(game_from_moves([]).initial_fen, STARTING_FEN)

    def test_wrap(self):
        moves = ["Nf3", "Nf6", "Ng1", "Ng8"] * 10
        text = game_from_moves(moves).to_pgn(wrap=40)
        self.assertTrue(all(len(line) <= 40 for line in text.splitlines() if not line.startswith("[")))


class CommentHelpersTest(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(format_clock(300000), "0:05:00")
        self.assertEqual(format_clock(3723000), "1:02:03")
        self.assertEqual(format_clock(5400), "0:00:05.4")
        self.assertEqual(parse_clock("[%clk 1:02:03]"), 3723000)
        self.assertEqual(parse_clock("[%clk 0:00:05.4]"), 5400)
        self.assertIsNone(parse_clock("no clock"))

    def test_eval(self):
        self.assertEqual(parse_eval("[%eval -1.25]"), ("cp", -125))
        self.assertEqual(parse_eval("[%eval #-3]"), ("mate", -3))
        self.assertEqual(parse_eval("[%eval 0.17,20]"), ("cp", 17))
        self.assertIsNone(parse_eval("nothing"))


if __name__ == "__main__":
    unittest.main()
