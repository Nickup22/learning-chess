import unittest

from chesslab.rating import (Glicko, elo_difference, elo_expected, elo_update, glicko2_update, match_stats,
                             move_accuracy, perf_for_time_control, rate_game, win_percent)


class GlickoTest(unittest.TestCase):
    def test_glickman_example(self):
        # The worked example from Glickman's "Example of the Glicko-2 system".
        player = Glicko(1500, 200, 0.06)
        results = [(Glicko(1400, 30), 1), (Glicko(1550, 100), 0), (Glicko(1700, 300), 0)]
        new = glicko2_update(player, results)
        self.assertAlmostEqual(new.rating, 1464.06, delta=0.1)
        self.assertAlmostEqual(new.rd, 151.52, delta=0.1)
        self.assertAlmostEqual(new.vol, 0.05999, delta=0.0001)

    def test_rate_game_is_symmetric(self):
        white, black = rate_game(Glicko(), Glicko(), 1.0)
        self.assertGreater(white.rating, 1500)
        self.assertAlmostEqual(white.rating - 1500, 1500 - black.rating, places=6)
        draw_w, draw_b = rate_game(Glicko(), Glicko(), 0.5)
        self.assertAlmostEqual(draw_w.rating, 1500, places=6)
        self.assertAlmostEqual(draw_b.rating, 1500, places=6)

    def test_upset_moves_more(self):
        strong, weak = Glicko(2000, 60), Glicko(1500, 60)
        expected_win = rate_game(strong, weak, 1.0)[0].rating - 2000
        upset = 1500 - rate_game(strong, weak, 0.0)[1].rating
        self.assertLess(expected_win, -upset)

    def test_decay_and_provisional(self):
        g = Glicko(1700, 60, 0.06)
        self.assertFalse(g.provisional)
        self.assertGreater(g.decayed(365).rd, 60)
        self.assertLessEqual(g.decayed(100000).rd, 350)
        self.assertEqual(g.decayed(0).rd, 60)
        self.assertTrue(Glicko().provisional)

    def test_bounds(self):
        g = Glicko(100, 45)
        for _ in range(20):
            g = glicko2_update(g, [(Glicko(3000, 45), 0)])
        self.assertGreaterEqual(g.rating, 100)
        self.assertGreaterEqual(g.rd, 45)


class EloTest(unittest.TestCase):
    def test_expected(self):
        self.assertAlmostEqual(elo_expected(1500, 1500), 0.5)
        self.assertAlmostEqual(elo_expected(1900, 1500), 10 / 11)
        self.assertAlmostEqual(elo_update(1500, 1500, 1, k=20), 1510)

    def test_difference(self):
        self.assertAlmostEqual(elo_difference(0.5), 0.0)
        self.assertAlmostEqual(elo_difference(10 / 11), 400, places=6)
        self.assertLess(elo_difference(0.25), 0)

    def test_match_stats(self):
        stats = match_stats(30, 40, 30)
        self.assertEqual(stats["games"], 100)
        self.assertEqual(stats["elo"], 0.0)
        self.assertAlmostEqual(stats["los"], 0.5)
        self.assertGreater(stats["error"], 0)
        stats = match_stats(60, 20, 20)
        self.assertGreater(stats["elo"], 100)
        self.assertGreater(stats["los"], 0.99)
        self.assertEqual(match_stats(0, 0, 0)["games"], 0)


class PerfTest(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(perf_for_time_control(60, 0), "bullet")
        self.assertEqual(perf_for_time_control(120, 1), "bullet")
        self.assertEqual(perf_for_time_control(180, 0), "blitz")
        self.assertEqual(perf_for_time_control(300, 3), "blitz")
        self.assertEqual(perf_for_time_control(600, 0), "rapid")
        self.assertEqual(perf_for_time_control(900, 10), "rapid")
        self.assertEqual(perf_for_time_control(1800, 0), "classical")
        self.assertEqual(perf_for_time_control(None), "correspondence")

    def test_win_percent_and_accuracy(self):
        self.assertAlmostEqual(win_percent(0), 50)
        self.assertGreater(win_percent(300), 75)
        self.assertAlmostEqual(win_percent(200) + win_percent(-200), 100)
        self.assertAlmostEqual(move_accuracy(60, 60), 100, delta=0.01)
        self.assertLess(move_accuracy(80, 20), 20)
        self.assertEqual(move_accuracy(40, 70), move_accuracy(50, 50))


if __name__ == "__main__":
    unittest.main()
