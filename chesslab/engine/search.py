"""ChessLab's built-in engine: alpha-beta search in pure Python.

It is deliberately simple and readable - a baseline to experiment from:
iterative deepening, principal variation search, transposition table,
null-move pruning, MVV-LVA / killer / history move ordering, quiescence search
and a tapered piece-square-table evaluation.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from ..core.board import BISHOP, BLACK, KING, KNIGHT, PAWN, QUEEN, ROOK, WHITE, Board, Move

MATE = 30000
INF = 32000
MATE_BOUND = MATE - 512

VALUES = (0, 100, 320, 330, 500, 900, 0)

# Piece-square tables from White's point of view, rank 8 first (a8..h8, ..., a1..h1).
_PST = {
    PAWN: (
        0, 0, 0, 0, 0, 0, 0, 0,
        50, 50, 50, 50, 50, 50, 50, 50,
        10, 10, 20, 30, 30, 20, 10, 10,
        5, 5, 10, 25, 25, 10, 5, 5,
        0, 0, 0, 20, 20, 0, 0, 0,
        5, -5, -10, 0, 0, -10, -5, 5,
        5, 10, 10, -20, -20, 10, 10, 5,
        0, 0, 0, 0, 0, 0, 0, 0),
    KNIGHT: (
        -50, -40, -30, -30, -30, -30, -40, -50,
        -40, -20, 0, 0, 0, 0, -20, -40,
        -30, 0, 10, 15, 15, 10, 0, -30,
        -30, 5, 15, 20, 20, 15, 5, -30,
        -30, 0, 15, 20, 20, 15, 0, -30,
        -30, 5, 10, 15, 15, 10, 5, -30,
        -40, -20, 0, 5, 5, 0, -20, -40,
        -50, -40, -30, -30, -30, -30, -40, -50),
    BISHOP: (
        -20, -10, -10, -10, -10, -10, -10, -20,
        -10, 0, 0, 0, 0, 0, 0, -10,
        -10, 0, 5, 10, 10, 5, 0, -10,
        -10, 5, 5, 10, 10, 5, 5, -10,
        -10, 0, 10, 10, 10, 10, 0, -10,
        -10, 10, 10, 10, 10, 10, 10, -10,
        -10, 5, 0, 0, 0, 0, 5, -10,
        -20, -10, -10, -10, -10, -10, -10, -20),
    ROOK: (
        0, 0, 0, 0, 0, 0, 0, 0,
        5, 10, 10, 10, 10, 10, 10, 5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        0, 0, 0, 5, 5, 0, 0, 0),
    QUEEN: (
        -20, -10, -10, -5, -5, -10, -10, -20,
        -10, 0, 0, 0, 0, 0, 0, -10,
        -10, 0, 5, 5, 5, 5, 0, -10,
        -5, 0, 5, 5, 5, 5, 0, -5,
        0, 0, 5, 5, 5, 5, 0, -5,
        -10, 5, 5, 5, 5, 5, 0, -10,
        -10, 0, 5, 0, 0, 0, 0, -10,
        -20, -10, -10, -5, -5, -10, -10, -20),
}
_KING_MG = (
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -20, -30, -30, -40, -40, -30, -30, -20,
    -10, -20, -20, -20, -20, -20, -20, -10,
    20, 20, 0, 0, 0, 0, 20, 20,
    20, 30, 10, 0, 0, 10, 30, 20)
_KING_EG = (
    -50, -40, -30, -20, -20, -30, -40, -50,
    -30, -20, -10, 0, 0, -10, -20, -30,
    -30, -10, 20, 30, 30, 20, -10, -30,
    -30, -10, 30, 40, 40, 30, -10, -30,
    -30, -10, 30, 40, 40, 30, -10, -30,
    -30, -10, 20, 30, 30, 20, -10, -30,
    -30, -30, 0, 0, 0, 0, -30, -30,
    -50, -30, -30, -30, -30, -30, -30, -50)

PHASE_WEIGHT = (0, 0, 1, 1, 2, 4, 0)
MAX_PHASE = 24

# TABLE[piece][sq]: material + placement, positive for White, negative for Black.
TABLE = [[0] * 64 for _ in range(16)]
PHASE = [0] * 16
for _t, _pst in _PST.items():
    for _sq in range(64):
        TABLE[_t][_sq] = VALUES[_t] + _pst[_sq ^ 56]
        TABLE[_t | 8][_sq] = -(VALUES[_t] + _pst[_sq])
    PHASE[_t] = PHASE[_t | 8] = PHASE_WEIGHT[_t]
KING_MG_W = [_KING_MG[sq ^ 56] for sq in range(64)]
KING_EG_W = [_KING_EG[sq ^ 56] for sq in range(64)]
KING_MG_B = list(_KING_MG)
KING_EG_B = list(_KING_EG)
WB, BB = BISHOP, BISHOP | 8


def evaluate(board: Board) -> int:
    """Static evaluation in centipawns from the side to move's point of view."""
    score = 0
    phase = 0
    wb = bb = 0
    sq = 0
    for p in board.squares:
        if p:
            score += TABLE[p][sq]
            phase += PHASE[p]
            if p == WB:
                wb += 1
            elif p == BB:
                bb += 1
        sq += 1
    if phase > MAX_PHASE:
        phase = MAX_PHASE
    wk, bk = board.king_sq
    score += ((KING_MG_W[wk] - KING_MG_B[bk]) * phase + (KING_EG_W[wk] - KING_EG_B[bk]) * (MAX_PHASE - phase)) // MAX_PHASE
    if wb >= 2:
        score += 30
    if bb >= 2:
        score -= 30
    return score if board.turn == WHITE else -score


class _Stop(Exception):
    pass


EXACT, LOWER, UPPER = 0, 1, 2


class Searcher:
    """Iterative-deepening alpha-beta searcher. Not thread-safe; call stop() from another thread."""

    def __init__(self, max_tt_entries: int = 1_000_000):
        self.tt: dict[int, tuple] = {}
        self.max_tt_entries = max_tt_entries
        self.nodes = 0
        self._stopped = False
        self._stop_event = None
        self._deadline = None
        self._node_limit = None
        self.killers = [[None, None] for _ in range(128)]
        self.history = [[0] * 64 for _ in range(64)]
        self._quiesce_enabled = True

    def stop(self) -> None:
        self._stopped = True

    def clear(self) -> None:
        self.tt.clear()
        self.history = [[0] * 64 for _ in range(64)]

    def _check_limits(self) -> None:
        if self._stopped or (self._stop_event is not None and self._stop_event.is_set()):
            raise _Stop
        if self._deadline is not None and time.monotonic() >= self._deadline:
            raise _Stop
        if self._node_limit is not None and self.nodes >= self._node_limit:
            raise _Stop

    def search(self, board: Board, depth: int = 64, movetime: float | None = None, nodes: int | None = None,
               noise: float = 0.0, on_info=None, rng: random.Random | None = None, stop_event=None):
        """Find the best move.

        movetime is in milliseconds. noise (centipawns) randomises the choice between
        root moves, which is how the weaker levels play more human-like mistakes.
        Returns (move, score, pv); move is None if there is no legal move.
        """
        self.nodes = 0
        self._stopped = False
        self._stop_event = stop_event
        self._deadline = time.monotonic() + movetime / 1000 if movetime else None
        self._node_limit = nodes
        self.killers = [[None, None] for _ in range(128)]
        if len(self.tt) > self.max_tt_entries:
            self.tt.clear()
        rng = rng or random.Random()
        root_moves = board.legal_moves()
        if not root_moves:
            return None, (-MATE if board.is_check() else 0), []
        start = time.monotonic()
        best_move, best_score, pv = root_moves[0], 0, [root_moves[0]]
        base_ply = board.ply
        for d in range(1, max(1, depth) + 1):
            try:
                score, move = self._root(board, d, root_moves, noise, rng)
            except _Stop:
                while board.ply > base_ply:  # never leave the caller's board mid-search
                    board.pop()
                break
            best_move, best_score = move, score
            root_moves.remove(move)
            root_moves.insert(0, move)
            pv = self._pv(board, move, d)
            elapsed = time.monotonic() - start
            if on_info is not None:
                on_info(d, score, self.nodes, elapsed, pv)
            if abs(score) >= MATE_BOUND and not noise:
                break
            if len(root_moves) == 1 and self._deadline is not None:
                break
            if self._deadline is not None and movetime and elapsed > movetime / 1000 * 0.5:
                break
        return best_move, best_score, pv

    def _root(self, board: Board, depth: int, moves: list, noise: float, rng: random.Random):
        alpha, beta = -INF, INF
        best_move, best_score = moves[0], -INF
        if noise:
            scored = []
            for m in moves:
                board.push(m)
                try:
                    s = -self._negamax(board, depth - 1, -INF, INF, 1, True)
                finally:
                    board.pop()
                scored.append((s, m))
            noisy = [(s + rng.gauss(0, noise), s, m) for s, m in scored]
            _, best_score, best_move = max(noisy, key=lambda x: x[0])
            return best_score, best_move
        for i, m in enumerate(moves):
            board.push(m)
            try:
                if i == 0:
                    s = -self._negamax(board, depth - 1, -beta, -alpha, 1, True)
                else:
                    s = -self._negamax(board, depth - 1, -alpha - 1, -alpha, 1, True)
                    if alpha < s < beta:
                        s = -self._negamax(board, depth - 1, -beta, -alpha, 1, True)
            finally:
                board.pop()
            if s > best_score:
                best_score, best_move = s, m
            if s > alpha:
                alpha = s
        self.tt[board.hash] = (depth, EXACT, best_score, best_move)
        return best_score, best_move

    def _pv(self, board: Board, first: Move, depth: int) -> list:
        pv = [first]
        b = board.copy()
        b.push(first)
        seen = {b.hash}
        for _ in range(depth - 1):
            entry = self.tt.get(b.hash)
            if not entry or entry[3] is None or entry[3] not in b.legal_moves():
                break
            b.push(entry[3])
            if b.hash in seen:
                break
            seen.add(b.hash)
            pv.append(entry[3])
        return pv

    def _order(self, board: Board, moves: list, tt_move, ply: int) -> list:
        s = board.squares
        killers = self.killers[ply] if ply < 128 else (None, None)
        history = self.history
        ep = board.ep

        def key(m):
            if m == tt_move:
                return 10_000_000
            victim = s[m.to_sq]
            attacker = s[m.from_sq] & 7
            if victim:
                return 1_000_000 + VALUES[victim & 7] * 10 - VALUES[attacker] // 10 + (VALUES[m.promotion] if m.promotion else 0)
            if m.promotion:
                return 900_000 + VALUES[m.promotion]
            if attacker == PAWN and m.to_sq == ep:
                return 1_000_000 + 1000 - 10
            if m == killers[0]:
                return 800_000
            if m == killers[1]:
                return 700_000
            return history[m.from_sq][m.to_sq]

        moves.sort(key=key, reverse=True)
        return moves

    def _negamax(self, board: Board, depth: int, alpha: int, beta: int, ply: int, allow_null: bool) -> int:
        self.nodes += 1
        if self.nodes & 1023 == 0:
            self._check_limits()
        if board.halfmove >= 100 or board.repetition_count() >= 2:
            return 0
        us = board.turn
        in_check = board.is_attacked(board.king_sq[us], us ^ 1)
        if in_check:
            depth += 1
        if depth <= 0:
            if not self._quiesce_enabled:
                return evaluate(board)
            return self._quiesce(board, alpha, beta, ply, 0)

        # Mate distance pruning.
        alpha = max(alpha, -MATE + ply)
        beta = min(beta, MATE - ply)
        if alpha >= beta:
            return alpha

        key = board.hash
        entry = self.tt.get(key)
        tt_move = None
        if entry is not None:
            e_depth, e_flag, e_score, tt_move = entry
            if e_depth >= depth:
                if e_score >= MATE_BOUND:
                    e_score -= ply
                elif e_score <= -MATE_BOUND:
                    e_score += ply
                if e_flag == EXACT or (e_flag == LOWER and e_score >= beta) or (e_flag == UPPER and e_score <= alpha):
                    return e_score

        if (allow_null and not in_check and depth >= 3 and beta < MATE_BOUND
                and self._has_pieces(board, us) and evaluate(board) >= beta):
            board.push_null()
            try:
                s = -self._negamax(board, depth - 3, -beta, -beta + 1, ply + 1, False)
            finally:
                board.pop_null()
            if s >= beta:
                return beta

        moves = self._order(board, board.pseudo_legal_moves(), tt_move, ply)
        original_alpha = alpha
        best_score, best_move = -INF, None
        legal = 0
        squares = board.squares
        for m in moves:
            capture = squares[m.to_sq] != 0
            board.push(m)
            if board.is_attacked(board.king_sq[us], us ^ 1):
                board.pop()
                continue
            legal += 1
            try:
                if legal == 1:
                    s = -self._negamax(board, depth - 1, -beta, -alpha, ply + 1, True)
                else:
                    # Late move reduction for quiet moves searched late.
                    reduce = 1 if (legal > 4 and depth >= 3 and not capture and not m.promotion and not in_check) else 0
                    s = -self._negamax(board, depth - 1 - reduce, -alpha - 1, -alpha, ply + 1, True)
                    if s > alpha and reduce:
                        s = -self._negamax(board, depth - 1, -alpha - 1, -alpha, ply + 1, True)
                    if alpha < s < beta:
                        s = -self._negamax(board, depth - 1, -beta, -alpha, ply + 1, True)
            finally:
                board.pop()
            if s > best_score:
                best_score, best_move = s, m
                if s > alpha:
                    alpha = s
                    if alpha >= beta:
                        if not capture and ply < 128:
                            k = self.killers[ply]
                            if k[0] != m:
                                k[1], k[0] = k[0], m
                            self.history[m.from_sq][m.to_sq] += depth * depth
                        break
        if legal == 0:
            return -MATE + ply if in_check else 0

        stored = best_score
        if stored >= MATE_BOUND:
            stored += ply
        elif stored <= -MATE_BOUND:
            stored -= ply
        flag = UPPER if best_score <= original_alpha else LOWER if best_score >= beta else EXACT
        self.tt[key] = (depth, flag, stored, best_move)
        return best_score

    @staticmethod
    def _has_pieces(board: Board, color: int) -> bool:
        for p in board.squares:
            if p and (p >> 3) == color and (p & 7) not in (PAWN, KING):
                return True
        return False

    def _quiesce(self, board: Board, alpha: int, beta: int, ply: int, qply: int) -> int:
        self.nodes += 1
        if self.nodes & 1023 == 0:
            self._check_limits()
        stand = evaluate(board)
        if stand >= beta:
            return stand
        if stand > alpha:
            alpha = stand
        if qply > 8:
            return stand
        us = board.turn
        s = board.squares
        moves = board.pseudo_legal_moves(captures_only=True)
        moves.sort(key=lambda m: VALUES[s[m.to_sq] & 7] * 10 - VALUES[s[m.from_sq] & 7] // 10 + VALUES[m.promotion],
                   reverse=True)
        for m in moves:
            gain = VALUES[s[m.to_sq] & 7] + (VALUES[m.promotion] - 100 if m.promotion else 0)
            if stand + gain + 200 < alpha:
                continue  # delta pruning
            board.push(m)
            if board.is_attacked(board.king_sq[us], us ^ 1):
                board.pop()
                continue
            try:
                score = -self._quiesce(board, -beta, -alpha, ply + 1, qply + 1)
            finally:
                board.pop()
            if score >= beta:
                return score
            if score > alpha:
                alpha = score
        return alpha


def score_to_uci(score: int) -> str:
    if score >= MATE_BOUND:
        return f"mate {(MATE - score + 1) // 2}"
    if score <= -MATE_BOUND:
        return f"mate {-((MATE + score) // 2)}"
    return f"cp {score}"


# -- strength levels -------------------------------------------------------------------
#
# Weak levels should lose the way people lose, not by playing random moves. Each root
# move is scored by a shallow search, then a move is drawn at random with probability
# falling off with its distance from the best score (a softmax with a temperature in
# centipawns). On top of that comes a "careless move": now and then the level picks a
# move by one-ply greed, grabbing material without looking at the reply - which is how
# beginners hang pieces. Higher levels search deeper, cool down and stop being careless.


@dataclass(frozen=True)
class Style:
    depth: int             # plies searched for every root move
    quiesce: bool          # resolve captures at the horizon (sees simple recaptures)
    temperature: float     # centipawns; 0 = always the best move
    careless: float        # probability of a one-ply greedy move
    movetime: int = 3000   # ms cap


# Level -> Style; level 0 plays random moves and the top level is a full clock-managed search.
LEVELS: dict[int, Style | None] = {
    0: None,
    1: Style(1, False, 200, 0.35),
    2: Style(1, True, 200, 0.30),
    3: Style(1, True, 150, 0.25),
    4: Style(1, True, 100, 0.18),
    5: Style(1, True, 70, 0.12),
    6: Style(2, True, 120, 0.15),
    7: Style(2, True, 90, 0.11),
    8: Style(2, True, 70, 0.09),
    9: Style(2, True, 55, 0.07),
    10: Style(2, True, 42, 0.055),
    11: Style(2, True, 32, 0.04),
    12: Style(2, True, 24, 0.03),
    13: Style(3, True, 18, 0.025),
    14: Style(3, True, 12, 0.015),
    15: Style(3, True, 6, 0.008),
    16: Style(4, True, 0, 0.0, 1500),
    17: None,
}
MAX_LEVEL = max(LEVELS)
RANDOM_LEVEL = 0


def _score_root(searcher: "Searcher", board: Board, moves: list, depth: int, quiesce: bool) -> list:
    """Full-window score of every root move at a fixed depth (side to move's POV)."""
    searcher._quiesce_enabled = quiesce
    scored = []
    try:
        for m in moves:
            board.push(m)
            try:
                if depth <= 1 and not quiesce:
                    s = -evaluate(board) if board.legal_moves() else (MATE if board.is_check() else 0)
                else:
                    s = -searcher._negamax(board, depth - 1, -INF, INF, 1, True)
            finally:
                board.pop()
            scored.append((s, m))
    finally:
        searcher._quiesce_enabled = True
    return scored


def _greedy(board: Board, moves: list, rng: random.Random) -> Move:
    """A careless move: whatever looks best one ply deep, without checking the reply."""
    best, best_score = moves[0], -INF
    for m in moves:
        board.push(m)
        s = -evaluate(board) + rng.gauss(0, 30)
        board.pop()
        if s > best_score:
            best, best_score = m, s
    return best


def _sample(scored: list, temperature: float, rng: random.Random):
    best = max(s for s, _ in scored)
    if temperature <= 0:
        top = [(s, m) for s, m in scored if s == best]
        return rng.choice(top)
    weights = [math.exp(-min(50.0, (best - s) / temperature)) for s, _ in scored]
    return rng.choices(scored, weights=weights)[0]


def choose_move(board: Board, level: int = MAX_LEVEL, movetime: float | None = None,
                rng: random.Random | None = None, searcher: Searcher | None = None, on_info=None,
                stop_event=None, depth: int = 64, nodes: int | None = None):
    """Pick a move at a strength level. Returns (move, score, pv)."""
    rng = rng or random.Random()
    level = max(0, min(MAX_LEVEL, level))
    searcher = searcher or Searcher()
    moves = board.legal_moves()
    if not moves:
        return None, (-MATE if board.is_check() else 0), []
    if level == RANDOM_LEVEL:
        return rng.choice(moves), 0, []
    style = LEVELS[level]
    if style is None:
        return searcher.search(board, depth=depth, movetime=movetime, nodes=nodes, rng=rng, on_info=on_info,
                               stop_event=stop_event)
    if len(moves) == 1:
        return moves[0], 0, [moves[0]]
    if style.careless and rng.random() < style.careless:
        move = _greedy(board, moves, rng)
        return move, 0, [move]
    cap = style.movetime if movetime is None else min(movetime, style.movetime)
    searcher.nodes = 0
    searcher._stopped = False
    searcher._stop_event = stop_event
    searcher._deadline = time.monotonic() + cap / 1000
    searcher._node_limit = None
    start = time.monotonic()
    scored = None
    for d in range(1, style.depth + 1):   # deepen while time allows; keep the last full pass
        try:
            scored = _score_root(searcher, board, moves, d, style.quiesce or d < style.depth)
        except _Stop:
            break
        if time.monotonic() - start > cap / 1000 * 0.4:
            break
    if scored is None:
        move = _greedy(board, moves, rng)
        return move, 0, [move]
    score, move = _sample(scored, style.temperature, rng)
    if on_info is not None:
        on_info(style.depth, score, searcher.nodes, time.monotonic() - start, [move])
    return move, score, [move]
