import unittest
from collections import Counter

from chesslab.server.tournaments import (Pairing, gauntlet_pairings, planned_games, roundrobin_pairings, standings,
                                         swiss_round)


def finish(pairings, result_of):
    for p in pairings:
        if p.status != "done":
            p.result, p.status = result_of(p), "done"


class PairingTest(unittest.TestCase):
    def test_roundrobin_everyone_meets_everyone(self):
        for n in (2, 3, 4, 5, 8):
            pairings = roundrobin_pairings(n, 2)
            self.assertEqual(len(pairings), planned_games("roundrobin", n, 2))
            pairs = Counter(frozenset((p.white, p.black)) for p in pairings)
            self.assertEqual(len(pairs), n * (n - 1) // 2)
            self.assertTrue(all(c == 2 for c in pairs.values()))
            # Over two cycles each pair plays once with each color.
            colors = Counter((p.white, p.black) for p in pairings)
            self.assertTrue(all(c == 1 for c in colors.values()), n)
            whites = Counter(p.white for p in pairings)
            self.assertTrue(all(whites[i] == n - 1 for i in range(n)), (n, whites))

    def test_roundrobin_rounds_have_no_double_booking(self):
        pairings = roundrobin_pairings(6, 1)
        by_round = {}
        for p in pairings:
            by_round.setdefault(p.round, []).extend([p.white, p.black])
        self.assertEqual(len(by_round), 5)
        self.assertTrue(all(len(v) == len(set(v)) == 6 for v in by_round.values()))

    def test_gauntlet(self):
        pairings = gauntlet_pairings(4, 2)
        self.assertEqual(len(pairings), 6)
        self.assertTrue(all(0 in (p.white, p.black) for p in pairings))
        self.assertEqual(Counter(p.white for p in pairings)[0], 3)

    def test_swiss_avoids_rematches_and_gives_byes(self):
        n = 5
        pairings = swiss_round(n, [], 0)
        self.assertEqual(sum(1 for p in pairings if p.black < 0), 1)
        for rnd in range(1, 4):
            finish(pairings, lambda p: "1-0" if p.white < p.black else "0-1")
            new = swiss_round(n, pairings, rnd)
            met = {frozenset((p.white, p.black)) for p in pairings if p.black >= 0}
            for p in new:
                if p.black >= 0:
                    self.assertNotIn(frozenset((p.white, p.black)), met)
            byes = [p.white for p in pairings + new if p.black < 0]
            self.assertEqual(len(byes), len(set(byes)))       # nobody gets two byes
            pairings += new
        players = Counter()
        for p in pairings:
            players[p.white] += 1
            if p.black >= 0:
                players[p.black] += 1
        self.assertEqual(set(players.values()), {4})

    def test_standings_and_tiebreaks(self):
        pairings = [Pairing(0, 0, 0, 1, result="1-0", status="done"),
                    Pairing(0, 1, 2, 3, result="1/2-1/2", status="done"),
                    Pairing(1, 0, 0, 2, result="1/2-1/2", status="done"),
                    Pairing(1, 1, 1, 3, result="0-1", status="done"),
                    Pairing(2, 0, 3, 0, status="pending")]
        table = standings(4, pairings, "roundrobin")
        self.assertEqual([s.index for s in table], [0, 3, 2, 1])
        self.assertEqual((table[0].score, table[0].games, table[0].wins, table[0].draws), (1.5, 2, 1, 1))
        # Sonneborn-Berger: 0 beat 1 (0 points) and drew with 2 (1 point) -> 0.5
        self.assertEqual(table[0].tiebreak, 0.5)


if __name__ == "__main__":
    unittest.main()
