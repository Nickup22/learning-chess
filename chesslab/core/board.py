"""Chess rules: board representation, legal move generation, FEN and SAN.

Squares are numbered 0..63 (a1 = 0, b1 = 1, ..., h8 = 63).
A piece is a small int: ``piece_type | (color << 3)``; 0 is an empty square.
White pieces are 1..6, black pieces are 9..14.
"""

from __future__ import annotations

import random
import re

WHITE, BLACK = 0, 1
COLOR_NAMES = ("white", "black")
PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING = 1, 2, 3, 4, 5, 6
PIECE_LETTERS = " pnbrqk"  # indexed by piece type
FILES = "abcdefgh"
RANKS = "12345678"
STARTING_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

# Castling rights bits.
WK, WQ, BK, BQ = 1, 2, 4, 8


class IllegalMoveError(ValueError):
    """Raised when a move is malformed, illegal or ambiguous."""


class InvalidFenError(ValueError):
    """Raised when a FEN string does not describe a valid position."""


def make_piece(ptype: int, color: int) -> int:
    return ptype | (color << 3)


def square_name(sq: int) -> str:
    return FILES[sq & 7] + RANKS[sq >> 3]


def parse_square(name: str) -> int:
    if len(name) != 2 or name[0] not in FILES or name[1] not in RANKS:
        raise ValueError(f"invalid square: {name!r}")
    return (ord(name[1]) - 49) * 8 + (ord(name[0]) - 97)


def piece_symbol(piece: int) -> str:
    letter = PIECE_LETTERS[piece & 7]
    return letter.upper() if piece >> 3 == WHITE else letter


_PIECE_FROM_SYMBOL = {piece_symbol(make_piece(t, c)): make_piece(t, c)
                      for t in range(1, 7) for c in (WHITE, BLACK)}
_SAN_PIECE = {"N": KNIGHT, "B": BISHOP, "R": ROOK, "Q": QUEEN, "K": KING}


# ---------------------------------------------------------------------------
# Precomputed attack tables
# ---------------------------------------------------------------------------

def _step_table(deltas):
    table = []
    for sq in range(64):
        f, r = sq & 7, sq >> 3
        table.append(tuple((r + dr) * 8 + f + df for df, dr in deltas
                           if 0 <= f + df < 8 and 0 <= r + dr < 8))
    return tuple(table)


def _ray_table(directions):
    table = []
    for sq in range(64):
        rays = []
        for df, dr in directions:
            f, r = (sq & 7) + df, (sq >> 3) + dr
            ray = []
            while 0 <= f < 8 and 0 <= r < 8:
                ray.append(r * 8 + f)
                f += df
                r += dr
            if ray:
                rays.append(tuple(ray))
        table.append(tuple(rays))
    return tuple(table)


KNIGHT_ATTACKS = _step_table(((1, 2), (2, 1), (2, -1), (1, -2),
                              (-1, -2), (-2, -1), (-2, 1), (-1, 2)))
KING_ATTACKS = _step_table(((1, 0), (1, 1), (0, 1), (-1, 1),
                            (-1, 0), (-1, -1), (0, -1), (1, -1)))
ROOK_RAYS = _ray_table(((1, 0), (-1, 0), (0, 1), (0, -1)))
BISHOP_RAYS = _ray_table(((1, 1), (1, -1), (-1, 1), (-1, -1)))
QUEEN_RAYS = tuple(ROOK_RAYS[sq] + BISHOP_RAYS[sq] for sq in range(64))
# PAWN_ATTACKS[color][sq]: squares attacked by a pawn of `color` standing on sq.
PAWN_ATTACKS = (_step_table(((-1, 1), (1, 1))), _step_table(((-1, -1), (1, -1))))
SLIDER_RAYS = {BISHOP: BISHOP_RAYS, ROOK: ROOK_RAYS, QUEEN: QUEEN_RAYS}

# Castling rights that survive a move touching the given square.
CASTLE_MASK = [WK | WQ | BK | BQ] * 64
CASTLE_MASK[0] &= ~WQ
CASTLE_MASK[7] &= ~WK
CASTLE_MASK[4] &= ~(WK | WQ)
CASTLE_MASK[56] &= ~BQ
CASTLE_MASK[63] &= ~BK
CASTLE_MASK[60] &= ~(BK | BQ)

# Zobrist hashing (fixed seed: hashes are stable across runs).
_rng = random.Random(0x5EEDC0DE)
ZOBRIST_PIECE = [[_rng.getrandbits(64) for _ in range(64)] for _ in range(16)]
ZOBRIST_CASTLE = [_rng.getrandbits(64) for _ in range(16)]
ZOBRIST_EP = [_rng.getrandbits(64) for _ in range(8)]
ZOBRIST_SIDE = _rng.getrandbits(64)
del _rng


# ---------------------------------------------------------------------------
# Moves and outcomes
# ---------------------------------------------------------------------------

_UCI_RE = re.compile(r"^([a-h][1-8])([a-h][1-8])([qrbn])?$")
_SAN_RE = re.compile(r"^([NBRQK])?([a-h])?([1-8])?x?([a-h][1-8])(?:=?([NBRQnbrq]))?$")


class Move:
    """A move from one square to another, with optional promotion piece type."""

    __slots__ = ("from_sq", "to_sq", "promotion")

    def __init__(self, from_sq: int, to_sq: int, promotion: int = 0):
        self.from_sq = from_sq
        self.to_sq = to_sq
        self.promotion = promotion

    @classmethod
    def from_uci(cls, text: str) -> "Move":
        m = _UCI_RE.match(text.strip())
        if not m:
            raise IllegalMoveError(f"invalid UCI move: {text!r}")
        promo = PIECE_LETTERS.index(m.group(3)) if m.group(3) else 0
        return cls(parse_square(m.group(1)), parse_square(m.group(2)), promo)

    def uci(self) -> str:
        s = square_name(self.from_sq) + square_name(self.to_sq)
        return s + PIECE_LETTERS[self.promotion] if self.promotion else s

    __str__ = uci

    def __repr__(self) -> str:
        return f"Move.from_uci({self.uci()!r})"

    def __eq__(self, other) -> bool:
        return (isinstance(other, Move) and self.from_sq == other.from_sq
                and self.to_sq == other.to_sq and self.promotion == other.promotion)

    def __hash__(self) -> int:
        return self.from_sq | (self.to_sq << 6) | (self.promotion << 12)


class Outcome:
    """How a game ended. ``winner`` is WHITE, BLACK or None for a draw."""

    __slots__ = ("termination", "winner")

    def __init__(self, termination: str, winner: int | None):
        self.termination = termination
        self.winner = winner

    @property
    def result(self) -> str:
        if self.winner is None:
            return "1/2-1/2"
        return "1-0" if self.winner == WHITE else "0-1"

    def __repr__(self) -> str:
        return f"Outcome({self.termination!r}, {self.result})"


# ---------------------------------------------------------------------------
# Board
# ---------------------------------------------------------------------------

class Board:
    """A chess position with move history (for undo and repetition detection)."""

    def __init__(self, fen: str = STARTING_FEN):
        self.set_fen(fen)

    # -- setup ---------------------------------------------------------------

    def set_fen(self, fen: str) -> None:
        parts = fen.strip().split()
        if len(parts) == 4:
            parts += ["0", "1"]
        if len(parts) != 6:
            raise InvalidFenError(f"FEN must have 6 fields: {fen!r}")
        placement, side, castling, ep, halfmove, fullmove = parts

        squares = [0] * 64
        rows = placement.split("/")
        if len(rows) != 8:
            raise InvalidFenError("FEN placement must have 8 ranks")
        for i, row in enumerate(rows):
            rank, file = 7 - i, 0
            for ch in row:
                if ch.isdigit():
                    file += int(ch)
                elif ch in _PIECE_FROM_SYMBOL:
                    if file > 7:
                        raise InvalidFenError(f"rank {rank + 1} is too long")
                    squares[rank * 8 + file] = _PIECE_FROM_SYMBOL[ch]
                    file += 1
                else:
                    raise InvalidFenError(f"bad character in FEN: {ch!r}")
            if file != 8:
                raise InvalidFenError(f"rank {rank + 1} does not have 8 squares")

        if side not in ("w", "b"):
            raise InvalidFenError("side to move must be 'w' or 'b'")
        try:
            halfmove_n, fullmove_n = int(halfmove), int(fullmove)
        except ValueError:
            raise InvalidFenError("move counters must be integers") from None
        if halfmove_n < 0 or fullmove_n < 1:
            raise InvalidFenError("invalid move counters")

        kings = [[sq for sq in range(64) if squares[sq] == make_piece(KING, c)] for c in (WHITE, BLACK)]
        if len(kings[WHITE]) != 1 or len(kings[BLACK]) != 1:
            raise InvalidFenError("each side must have exactly one king")
        for sq in list(range(8)) + list(range(56, 64)):
            if squares[sq] & 7 == PAWN:
                raise InvalidFenError("pawns cannot stand on the first or last rank")

        rights = 0
        if castling != "-":
            for ch in castling:
                bit = {"K": WK, "Q": WQ, "k": BK, "q": BQ}.get(ch)
                if bit is None:
                    raise InvalidFenError(f"bad castling field: {castling!r}")
                rights |= bit
        # Drop castling rights that the piece placement makes impossible.
        wk, wr, bk, br = make_piece(KING, WHITE), make_piece(ROOK, WHITE), make_piece(KING, BLACK), make_piece(ROOK, BLACK)
        if squares[4] != wk:
            rights &= ~(WK | WQ)
        if squares[7] != wr:
            rights &= ~WK
        if squares[0] != wr:
            rights &= ~WQ
        if squares[60] != bk:
            rights &= ~(BK | BQ)
        if squares[63] != br:
            rights &= ~BK
        if squares[56] != br:
            rights &= ~BQ

        self.squares = squares
        self.turn = WHITE if side == "w" else BLACK
        self.castling = rights
        self.halfmove = halfmove_n
        self.fullmove = fullmove_n
        self.king_sq = [kings[WHITE][0], kings[BLACK][0]]
        self.ep = -1
        if ep != "-":
            try:
                ep_sq = parse_square(ep)
            except ValueError:
                raise InvalidFenError(f"bad en passant square: {ep!r}") from None
            if self._ep_is_capturable(ep_sq):
                self.ep = ep_sq

        if self.is_attacked(self.king_sq[self.turn ^ 1], self.turn):
            raise InvalidFenError("the side not to move is in check")

        self.hash = self._compute_hash()
        self._stack = []
        self._hashes = [self.hash]
        self.start_fen = self.fen()

    def _ep_is_capturable(self, ep_sq: int) -> bool:
        """True if ep_sq is a plausible en passant target with a capturing pawn."""
        s, us = self.squares, self.turn
        them = us ^ 1
        if (ep_sq >> 3) != (5 if us == WHITE else 2) or s[ep_sq]:
            return False
        pushed = ep_sq - 8 if us == WHITE else ep_sq + 8
        origin = ep_sq + 8 if us == WHITE else ep_sq - 8
        if s[pushed] != make_piece(PAWN, them) or s[origin]:
            return False
        return self._has_adjacent_pawn(pushed, us)

    def _has_adjacent_pawn(self, sq: int, color: int) -> bool:
        pawn = make_piece(PAWN, color)
        f = sq & 7
        return (f > 0 and self.squares[sq - 1] == pawn) or (f < 7 and self.squares[sq + 1] == pawn)

    def _compute_hash(self) -> int:
        h = 0
        for sq, p in enumerate(self.squares):
            if p:
                h ^= ZOBRIST_PIECE[p][sq]
        h ^= ZOBRIST_CASTLE[self.castling]
        if self.ep >= 0:
            h ^= ZOBRIST_EP[self.ep & 7]
        if self.turn == BLACK:
            h ^= ZOBRIST_SIDE
        return h

    def copy(self) -> "Board":
        b = Board.__new__(Board)
        b.squares = self.squares[:]
        b.turn = self.turn
        b.castling = self.castling
        b.halfmove = self.halfmove
        b.fullmove = self.fullmove
        b.king_sq = self.king_sq[:]
        b.ep = self.ep
        b.hash = self.hash
        b._stack = self._stack[:]
        b._hashes = self._hashes[:]
        b.start_fen = self.start_fen
        return b

    # -- output --------------------------------------------------------------

    def fen(self) -> str:
        rows = []
        for rank in range(7, -1, -1):
            row, empty = "", 0
            for file in range(8):
                p = self.squares[rank * 8 + file]
                if p:
                    if empty:
                        row += str(empty)
                        empty = 0
                    row += piece_symbol(p)
                else:
                    empty += 1
            if empty:
                row += str(empty)
            rows.append(row)
        castling = "".join(ch for ch, bit in (("K", WK), ("Q", WQ), ("k", BK), ("q", BQ))
                           if self.castling & bit) or "-"
        ep = square_name(self.ep) if self.ep >= 0 else "-"
        side = "w" if self.turn == WHITE else "b"
        return f"{'/'.join(rows)} {side} {castling} {ep} {self.halfmove} {self.fullmove}"

    def epd(self) -> str:
        """FEN without the move counters: identifies a position."""
        return " ".join(self.fen().split()[:4])

    def __str__(self) -> str:
        lines = []
        for rank in range(7, -1, -1):
            lines.append(" ".join(piece_symbol(p) if p else "." for p in self.squares[rank * 8:rank * 8 + 8]))
        return "\n".join(lines)

    def __repr__(self) -> str:
        return f"Board({self.fen()!r})"

    def piece_at(self, sq: int) -> int:
        return self.squares[sq]

    @property
    def move_stack(self) -> list[Move]:
        return [entry[0] for entry in self._stack]

    @property
    def ply(self) -> int:
        return len(self._stack)

    # -- attacks -------------------------------------------------------------

    def is_attacked(self, sq: int, by: int) -> bool:
        """Is square `sq` attacked by any piece of color `by`?"""
        s = self.squares
        pawn = PAWN | (by << 3)
        for a in PAWN_ATTACKS[by ^ 1][sq]:
            if s[a] == pawn:
                return True
        knight = KNIGHT | (by << 3)
        for a in KNIGHT_ATTACKS[sq]:
            if s[a] == knight:
                return True
        king = KING | (by << 3)
        for a in KING_ATTACKS[sq]:
            if s[a] == king:
                return True
        rook, bishop, queen = ROOK | (by << 3), BISHOP | (by << 3), QUEEN | (by << 3)
        for ray in ROOK_RAYS[sq]:
            for a in ray:
                p = s[a]
                if p:
                    if p == rook or p == queen:
                        return True
                    break
        for ray in BISHOP_RAYS[sq]:
            for a in ray:
                p = s[a]
                if p:
                    if p == bishop or p == queen:
                        return True
                    break
        return False

    def is_check(self) -> bool:
        return self.is_attacked(self.king_sq[self.turn], self.turn ^ 1)

    # -- move generation -----------------------------------------------------

    def pseudo_legal_moves(self, captures_only: bool = False) -> list[Move]:
        """Moves that obey piece movement rules but may leave the king in check.

        With captures_only, only captures and promotions are generated (and no castling).
        """
        moves = []
        add = moves.append
        s = self.squares
        us = self.turn
        them = us ^ 1
        ep = self.ep
        if us == WHITE:
            fwd, start_rank, promo_rank = 8, 1, 7
        else:
            fwd, start_rank, promo_rank = -8, 6, 0
        pawn_attacks = PAWN_ATTACKS[us]
        for frm in range(64):
            p = s[frm]
            if not p or (p >> 3) != us:
                continue
            t = p & 7
            if t == PAWN:
                to = frm + fwd
                if not s[to]:
                    if (to >> 3) == promo_rank:
                        for pr in (QUEEN, ROOK, BISHOP, KNIGHT):
                            add(Move(frm, to, pr))
                    elif not captures_only:
                        add(Move(frm, to))
                        if (frm >> 3) == start_rank and not s[to + fwd]:
                            add(Move(frm, to + fwd))
                for to in pawn_attacks[frm]:
                    q = s[to]
                    if (q and (q >> 3) == them) or to == ep:
                        if (to >> 3) == promo_rank:
                            for pr in (QUEEN, ROOK, BISHOP, KNIGHT):
                                add(Move(frm, to, pr))
                        else:
                            add(Move(frm, to))
            elif t == KNIGHT or t == KING:
                for to in (KNIGHT_ATTACKS if t == KNIGHT else KING_ATTACKS)[frm]:
                    q = s[to]
                    if q:
                        if (q >> 3) == them:
                            add(Move(frm, to))
                    elif not captures_only:
                        add(Move(frm, to))
            else:
                for ray in SLIDER_RAYS[t][frm]:
                    for to in ray:
                        q = s[to]
                        if q:
                            if (q >> 3) == them:
                                add(Move(frm, to))
                            break
                        if not captures_only:
                            add(Move(frm, to))
        if not captures_only and self.castling:
            self._add_castling(add)
        return moves

    def _add_castling(self, add) -> None:
        s, us = self.squares, self.turn
        them = us ^ 1
        if us == WHITE:
            k, ks, qs, rook = 4, WK, WQ, make_piece(ROOK, WHITE)
        else:
            k, ks, qs, rook = 60, BK, BQ, make_piece(ROOK, BLACK)
        if not self.castling & (ks | qs) or self.is_attacked(k, them):
            return
        if (self.castling & ks and s[k + 3] == rook and not s[k + 1] and not s[k + 2]
                and not self.is_attacked(k + 1, them) and not self.is_attacked(k + 2, them)):
            add(Move(k, k + 2))
        if (self.castling & qs and s[k - 4] == rook and not s[k - 1] and not s[k - 2] and not s[k - 3]
                and not self.is_attacked(k - 1, them) and not self.is_attacked(k - 2, them)):
            add(Move(k, k - 2))

    def legal_moves(self) -> list[Move]:
        us = self.turn
        result = []
        for m in self.pseudo_legal_moves():
            self.push(m)
            if not self.is_attacked(self.king_sq[us], us ^ 1):
                result.append(m)
            self.pop()
        return result

    def has_legal_move(self) -> bool:
        us = self.turn
        for m in self.pseudo_legal_moves():
            self.push(m)
            ok = not self.is_attacked(self.king_sq[us], us ^ 1)
            self.pop()
            if ok:
                return True
        return False

    def is_legal(self, move: Move) -> bool:
        return move in self.pseudo_legal_moves() and self._leaves_king_safe(move)

    def _leaves_king_safe(self, move: Move) -> bool:
        us = self.turn
        self.push(move)
        ok = not self.is_attacked(self.king_sq[us], us ^ 1)
        self.pop()
        return ok

    def is_capture(self, move: Move) -> bool:
        s = self.squares
        return bool(s[move.to_sq]) or (s[move.from_sq] & 7 == PAWN and move.to_sq == self.ep)

    def is_castling(self, move: Move) -> bool:
        return self.squares[move.from_sq] & 7 == KING and abs(move.to_sq - move.from_sq) == 2

    # -- making moves --------------------------------------------------------

    def push(self, move: Move) -> None:
        """Make a move without checking legality (use push_uci/push_san for input)."""
        s = self.squares
        frm, to = move.from_sq, move.to_sq
        piece = s[frm]
        ptype = piece & 7
        us = self.turn
        h = self.hash
        captured = s[to]
        cap_sq = to
        if ptype == PAWN and to == self.ep:
            cap_sq = to - 8 if us == WHITE else to + 8
            captured = s[cap_sq]
            s[cap_sq] = 0
            h ^= ZOBRIST_PIECE[captured][cap_sq]
        elif captured:
            h ^= ZOBRIST_PIECE[captured][to]
        self._stack.append((move, captured, cap_sq, self.castling, self.ep, self.halfmove, self.hash))

        s[frm] = 0
        h ^= ZOBRIST_PIECE[piece][frm]
        placed = (move.promotion | (us << 3)) if move.promotion else piece
        s[to] = placed
        h ^= ZOBRIST_PIECE[placed][to]

        if ptype == KING:
            self.king_sq[us] = to
            if to - frm == 2:
                rf, rt = frm + 3, frm + 1
            elif frm - to == 2:
                rf, rt = frm - 4, frm - 1
            else:
                rf = -1
            if rf >= 0:
                rook = s[rf]
                s[rf] = 0
                s[rt] = rook
                h ^= ZOBRIST_PIECE[rook][rf] ^ ZOBRIST_PIECE[rook][rt]

        old_rights = self.castling
        rights = old_rights & CASTLE_MASK[frm] & CASTLE_MASK[to]
        if rights != old_rights:
            h ^= ZOBRIST_CASTLE[old_rights] ^ ZOBRIST_CASTLE[rights]
            self.castling = rights

        if self.ep >= 0:
            h ^= ZOBRIST_EP[self.ep & 7]
        self.ep = -1
        if ptype == PAWN and (to - frm == 16 or frm - to == 16) and self._has_adjacent_pawn(to, us ^ 1):
            self.ep = (frm + to) >> 1
            h ^= ZOBRIST_EP[self.ep & 7]

        if ptype == PAWN or captured:
            self.halfmove = 0
        else:
            self.halfmove += 1
        if us == BLACK:
            self.fullmove += 1
        self.turn = us ^ 1
        self.hash = h ^ ZOBRIST_SIDE
        self._hashes.append(self.hash)

    def pop(self) -> Move:
        """Undo the last move."""
        move, captured, cap_sq, castling, ep, halfmove, h = self._stack.pop()
        self._hashes.pop()
        s = self.squares
        us = self.turn ^ 1
        frm, to = move.from_sq, move.to_sq
        piece = s[to]
        if move.promotion:
            piece = PAWN | (us << 3)
        s[frm] = piece
        s[to] = 0
        if captured:
            s[cap_sq] = captured
        if piece & 7 == KING:
            self.king_sq[us] = frm
            if to - frm == 2:
                s[frm + 3], s[frm + 1] = s[frm + 1], 0
            elif frm - to == 2:
                s[frm - 4], s[frm - 1] = s[frm - 1], 0
        self.castling = castling
        self.ep = ep
        self.halfmove = halfmove
        self.hash = h
        if us == BLACK:
            self.fullmove -= 1
        self.turn = us
        return move

    def push_null(self) -> None:
        """Pass the turn (for search heuristics). Undo with pop_null()."""
        self._stack.append((None, 0, 0, self.castling, self.ep, self.halfmove, self.hash))
        h = self.hash
        if self.ep >= 0:
            h ^= ZOBRIST_EP[self.ep & 7]
            self.ep = -1
        self.halfmove += 1
        self.turn ^= 1
        self.hash = h ^ ZOBRIST_SIDE
        self._hashes.append(self.hash)

    def pop_null(self) -> None:
        _, _, _, self.castling, self.ep, self.halfmove, self.hash = self._stack.pop()
        self._hashes.pop()
        self.turn ^= 1

    # -- parsing moves -------------------------------------------------------

    def parse_uci(self, text: str) -> Move:
        move = Move.from_uci(text)
        legal = self.legal_moves()
        if move in legal:
            return move
        # Accept "king takes own rook" castling notation (e1h1, e1a1).
        s = self.squares
        if (s[move.from_sq] & 7 == KING and s[move.to_sq] == make_piece(ROOK, self.turn)
                and move.from_sq in (4, 60) and move.to_sq in (move.from_sq - 4, move.from_sq + 3)):
            castle = Move(move.from_sq, move.from_sq + (2 if move.to_sq > move.from_sq else -2))
            if castle in legal:
                return castle
        raise IllegalMoveError(f"illegal move {text!r} in {self.fen()}")

    def parse_san(self, text: str) -> Move:
        san = text.strip().rstrip("+#!?")
        legal = self.legal_moves()
        if san in ("O-O", "0-0", "O-O-O", "0-0-0"):
            long = len(san) == 5
            for m in legal:
                if self.is_castling(m) and (m.to_sq < m.from_sq) == long:
                    return m
            raise IllegalMoveError(f"illegal castling {text!r} in {self.fen()}")
        match = _SAN_RE.match(san)
        if not match:
            raise IllegalMoveError(f"invalid SAN: {text!r}")
        letter, from_file, from_rank, dest, promo = match.groups()
        ptype = _SAN_PIECE[letter] if letter else PAWN
        to = parse_square(dest)
        promo_type = PIECE_LETTERS.index(promo.lower()) if promo else 0
        candidates = []
        for m in legal:
            if m.to_sq != to or self.squares[m.from_sq] & 7 != ptype or m.promotion != promo_type:
                continue
            if from_file and FILES[m.from_sq & 7] != from_file:
                continue
            if from_rank and RANKS[m.from_sq >> 3] != from_rank:
                continue
            if ptype == KING and self.is_castling(m):
                continue
            candidates.append(m)
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            raise IllegalMoveError(f"illegal move {text!r} in {self.fen()}")
        raise IllegalMoveError(f"ambiguous move {text!r} in {self.fen()}")

    def parse_move(self, text: str) -> Move:
        """Parse a move in UCI (e2e4) or SAN (e4, Nf3, O-O) notation."""
        text = text.strip()
        if _UCI_RE.match(text):
            return self.parse_uci(text)
        return self.parse_san(text)

    def push_uci(self, text: str) -> Move:
        move = self.parse_uci(text)
        self.push(move)
        return move

    def push_san(self, text: str) -> Move:
        move = self.parse_san(text)
        self.push(move)
        return move

    def san(self, move: Move) -> str:
        """Standard algebraic notation of a legal move in this position."""
        s = self.squares
        piece = s[move.from_sq]
        ptype = piece & 7
        if ptype == KING and abs(move.to_sq - move.from_sq) == 2:
            text = "O-O" if move.to_sq > move.from_sq else "O-O-O"
        else:
            capture = self.is_capture(move)
            if ptype == PAWN:
                text = (FILES[move.from_sq & 7] + "x" if capture else "") + square_name(move.to_sq)
                if move.promotion:
                    text += "=" + PIECE_LETTERS[move.promotion].upper()
            else:
                text = PIECE_LETTERS[ptype].upper()
                rivals = [m.from_sq for m in self.legal_moves()
                          if m.to_sq == move.to_sq and m.from_sq != move.from_sq and s[m.from_sq] == piece]
                if rivals:
                    same_file = any((r & 7) == (move.from_sq & 7) for r in rivals)
                    same_rank = any((r >> 3) == (move.from_sq >> 3) for r in rivals)
                    if not same_file:
                        text += FILES[move.from_sq & 7]
                    elif not same_rank:
                        text += RANKS[move.from_sq >> 3]
                    else:
                        text += square_name(move.from_sq)
                if capture:
                    text += "x"
                text += square_name(move.to_sq)
        self.push(move)
        if self.is_check():
            text += "+" if self.has_legal_move() else "#"
        self.pop()
        return text

    def variation_san(self, moves) -> list[str]:
        """SAN for a sequence of moves starting from this position."""
        result = []
        board = self.copy()
        for m in moves:
            result.append(board.san(m))
            board.push(m)
        return result

    # -- game state ----------------------------------------------------------

    def repetition_count(self) -> int:
        """How many times the current position has occurred (since the last irreversible move)."""
        hashes = self._hashes
        n = len(hashes)
        h = hashes[-1]
        count = 1
        stop = max(0, n - 1 - self.halfmove)
        i = n - 3
        while i >= stop:
            if hashes[i] == h:
                count += 1
            i -= 2
        return count

    def is_insufficient_material(self) -> bool:
        """Neither side can possibly checkmate."""
        return not self.has_mating_material(WHITE) and not self.has_mating_material(BLACK)

    def has_mating_material(self, color: int) -> bool:
        """Could `color` deliver checkmate with some sequence of legal moves?

        Used for the "timeout vs insufficient material" rule. Simplified like most
        servers: a lone king, or king + one minor piece against a bare king, cannot mate.
        """
        own, other, bishop_colors = [], [], set()
        for sq, p in enumerate(self.squares):
            t = p & 7
            if not p or t == KING:
                continue
            (own if p >> 3 == color else other).append(t)
            if t == BISHOP:
                bishop_colors.add(((sq >> 3) + (sq & 7)) & 1)
        if not own:
            return False
        if any(t in (PAWN, ROOK, QUEEN) for t in own):
            return True
        # Only minor pieces left for `color`.
        if all(t == BISHOP for t in own + other) and len(bishop_colors) == 1:
            return False  # bishops all on one square color can never mate
        if len(own) >= 2:
            return True
        # A single minor piece mates only with help from the opponent's own pieces.
        return bool(other)

    def outcome(self, claim_draw: bool = True) -> Outcome | None:
        """The game result if the position is terminal, else None.

        With claim_draw, threefold repetition and the fifty-move rule end the game
        (as on most online servers).
        """
        if not self.has_legal_move():
            if self.is_check():
                return Outcome("checkmate", self.turn ^ 1)
            return Outcome("stalemate", None)
        if self.is_insufficient_material():
            return Outcome("insufficient", None)
        if claim_draw:
            if self.halfmove >= 100:
                return Outcome("fifty", None)
            if self.repetition_count() >= 3:
                return Outcome("repetition", None)
        return None

    def is_checkmate(self) -> bool:
        return self.is_check() and not self.has_legal_move()

    def is_stalemate(self) -> bool:
        return not self.is_check() and not self.has_legal_move()

    @classmethod
    def from_moves(cls, moves, fen: str = STARTING_FEN) -> "Board":
        """Replay UCI (or SAN) moves from a starting position."""
        board = cls(fen)
        for text in moves:
            board.push(board.parse_move(text))
        return board


def perft(board: Board, depth: int) -> int:
    """Count leaf nodes of the legal move tree (for move generator testing)."""
    if depth == 0:
        return 1
    us = board.turn
    total = 0
    for m in board.pseudo_legal_moves():
        board.push(m)
        if not board.is_attacked(board.king_sq[us], us ^ 1):
            total += 1 if depth == 1 else perft(board, depth - 1)
        board.pop()
    return total
