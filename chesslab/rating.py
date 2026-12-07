"""Ratings: Glicko-2 (used by the server), classic Elo helpers and match statistics.

Glicko-2 follows Mark Glickman's paper "Example of the Glicko-2 system" (2012).
Like most online servers we update after every game (one game = one rating period)
and let the rating deviation grow while a player is inactive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SCALE = 173.7178
DEFAULT_RATING = 1500.0
DEFAULT_RD = 350.0
DEFAULT_VOL = 0.06
TAU = 0.5
MIN_RD, MAX_RD = 45.0, 350.0
MIN_RATING, MAX_RATING = 100.0, 4000.0
PROVISIONAL_RD = 110.0
# How many rating periods pass per day of inactivity (controls RD growth).
PERIODS_PER_DAY = 0.21436


@dataclass
class Glicko:
    rating: float = DEFAULT_RATING
    rd: float = DEFAULT_RD
    vol: float = DEFAULT_VOL

    @property
    def provisional(self) -> bool:
        return self.rd > PROVISIONAL_RD

    def decayed(self, idle_days: float) -> "Glicko":
        """RD grows with inactivity (pre-rating-period step of Glicko-2)."""
        if idle_days <= 0:
            return Glicko(self.rating, self.rd, self.vol)
        phi = self.rd / SCALE
        phi = math.sqrt(phi * phi + self.vol * self.vol * idle_days * PERIODS_PER_DAY)
        return Glicko(self.rating, min(MAX_RD, phi * SCALE), self.vol)


def _g(phi: float) -> float:
    return 1.0 / math.sqrt(1.0 + 3.0 * phi * phi / (math.pi * math.pi))


def _e(mu: float, mu_j: float, phi_j: float) -> float:
    return 1.0 / (1.0 + math.exp(-_g(phi_j) * (mu - mu_j)))


def glicko2_update(player: Glicko, results, tau: float = TAU) -> Glicko:
    """New rating after a rating period.

    results: iterable of (opponent: Glicko, score) with score 1, 0.5 or 0.
    """
    results = list(results)
    mu = (player.rating - DEFAULT_RATING) / SCALE
    phi = player.rd / SCALE
    sigma = player.vol
    if not results:
        phi_star = math.sqrt(phi * phi + sigma * sigma)
        return Glicko(player.rating, min(MAX_RD, phi_star * SCALE), sigma)

    v_inv = 0.0
    delta_sum = 0.0
    for opp, score in results:
        mu_j = (opp.rating - DEFAULT_RATING) / SCALE
        phi_j = opp.rd / SCALE
        g = _g(phi_j)
        e = _e(mu, mu_j, phi_j)
        v_inv += g * g * e * (1.0 - e)
        delta_sum += g * (score - e)
    v = 1.0 / v_inv
    delta = v * delta_sum

    # New volatility (Illinois algorithm, step 5 of the paper).
    a = math.log(sigma * sigma)
    eps = 1e-6

    def f(x: float) -> float:
        ex = math.exp(x)
        return (ex * (delta * delta - phi * phi - v - ex) / (2.0 * (phi * phi + v + ex) ** 2)
                - (x - a) / (tau * tau))

    big_a = a
    if delta * delta > phi * phi + v:
        big_b = math.log(delta * delta - phi * phi - v)
    else:
        k = 1
        while f(a - k * tau) < 0:
            k += 1
        big_b = a - k * tau
    f_a, f_b = f(big_a), f(big_b)
    for _ in range(100):
        if abs(big_b - big_a) <= eps:
            break
        big_c = big_a + (big_a - big_b) * f_a / (f_b - f_a)
        f_c = f(big_c)
        if f_c * f_b <= 0:
            big_a, f_a = big_b, f_b
        else:
            f_a /= 2.0
        big_b, f_b = big_c, f_c
    new_sigma = math.exp(big_a / 2.0)

    phi_star = math.sqrt(phi * phi + new_sigma * new_sigma)
    new_phi = 1.0 / math.sqrt(1.0 / (phi_star * phi_star) + 1.0 / v)
    new_mu = mu + new_phi * new_phi * delta_sum
    rating = min(MAX_RATING, max(MIN_RATING, new_mu * SCALE + DEFAULT_RATING))
    rd = min(MAX_RD, max(MIN_RD, new_phi * SCALE))
    return Glicko(rating, rd, new_sigma)


def rate_game(white: Glicko, black: Glicko, score_white: float) -> tuple[Glicko, Glicko]:
    """Update both players after a single game."""
    return (glicko2_update(white, [(black, score_white)]),
            glicko2_update(black, [(white, 1.0 - score_white)]))


# -- Elo -----------------------------------------------------------------------

def elo_expected(rating_a: float, rating_b: float) -> float:
    """Expected score of A against B."""
    return 1.0 / (1.0 + 10.0 ** ((rating_b - rating_a) / 400.0))


def elo_update(rating_a: float, rating_b: float, score_a: float, k: float = 20.0) -> float:
    return rating_a + k * (score_a - elo_expected(rating_a, rating_b))


def elo_difference(score: float) -> float:
    """Elo difference implied by a score fraction (0 < score < 1)."""
    score = min(max(score, 1e-6), 1 - 1e-6)
    return -400.0 * math.log10(1.0 / score - 1.0)


def match_stats(wins: int, draws: int, losses: int) -> dict:
    """Score, Elo difference and a ~95% error margin for an engine match."""
    n = wins + draws + losses
    if n == 0:
        return {"games": 0, "score": 0.0, "elo": 0.0, "error": 0.0, "los": 0.5}
    score = (wins + 0.5 * draws) / n
    w, d, l = wins / n, draws / n, losses / n
    variance = w * (1 - score) ** 2 + d * (0.5 - score) ** 2 + l * (0 - score) ** 2
    stderr = math.sqrt(variance / n) if n > 1 else 0.0
    lo, hi = score - 1.96 * stderr, score + 1.96 * stderr
    elo = elo_difference(score)
    error = (elo_difference(min(hi, 0.999999)) - elo_difference(max(lo, 0.000001))) / 2 if stderr else 0.0
    los = 0.5 * (1 + math.erf((wins - losses) / math.sqrt(2 * (wins + losses)))) if wins + losses else 0.5
    return {"games": n, "score": score, "elo": round(elo, 1) + 0.0, "error": round(error, 1), "los": los}


# -- performance categories --------------------------------------------------------

PERFS = ("bullet", "blitz", "rapid", "classical", "correspondence", "puzzle")


def perf_for_time_control(base_seconds: float | None, increment_seconds: float = 0) -> str:
    """Speed category from estimated game duration (base + 40 x increment)."""
    if base_seconds is None:
        return "correspondence"
    estimate = base_seconds + 40 * increment_seconds
    if estimate < 180:
        return "bullet"
    if estimate < 480:
        return "blitz"
    if estimate < 1500:
        return "rapid"
    return "classical"


# -- engine evaluation helpers -------------------------------------------------

def win_percent(cp: float) -> float:
    """Winning chances (0..100) for the side the centipawn score favours (lichess model)."""
    cp = max(-1000.0, min(1000.0, cp))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp)) - 1.0)


def move_accuracy(win_before: float, win_after: float) -> float:
    """Accuracy (0..100) of a move from the mover's winning chances before/after."""
    drop = max(0.0, win_before - win_after)
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * drop) - 3.1669))
