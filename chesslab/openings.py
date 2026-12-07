"""Opening names and "book" positions.

Data: lichess-org/chess-openings (CC0), stored in chesslab/data/openings.tsv as
positions (FEN without move counters) reached along every named line. A position
with a name is a named opening; one without a name is theory between named ones.
"""

from __future__ import annotations

import os
from functools import lru_cache

from .core.board import Board

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "openings.tsv")


def position_key(board_or_fen) -> str:
    fen = board_or_fen.fen() if isinstance(board_or_fen, Board) else board_or_fen
    return " ".join(fen.split()[:4])


@lru_cache(maxsize=1)
def _table() -> dict[str, tuple[str, str] | None]:
    table: dict[str, tuple[str, str] | None] = {}
    try:
        with open(DATA, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("#"):
                    continue
                key, eco, name = (line.rstrip("\n").split("\t") + ["", ""])[:3]
                table[key] = (eco, name) if name else None
    except OSError:
        pass
    return table


def is_book(board_or_fen) -> bool:
    return position_key(board_or_fen) in _table()


def lookup(board_or_fen) -> dict | None:
    """{"eco", "name"} if this exact position is a named opening."""
    entry = _table().get(position_key(board_or_fen))
    return {"eco": entry[0], "name": entry[1]} if entry else None


def opening_of(fens: list[str]) -> dict | None:
    """The deepest named opening reached in a game (fens = positions from the start)."""
    found = None
    for i, fen in enumerate(fens[1:], 1):
        if not is_book(fen):
            break
        entry = lookup(fen)
        if entry is not None:
            found = dict(entry, ply=i)
    return found
