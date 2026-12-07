"""Puzzles: import (lichess CSV format), serving and checking solutions."""

from __future__ import annotations

import csv
import io
import random

from ..core.board import COLOR_NAMES, Board, IllegalMoveError, InvalidFenError

LICHESS_COLUMNS = ["PuzzleId", "FEN", "Moves", "Rating", "RatingDeviation", "Popularity", "NbPlays",
                   "Themes", "GameUrl", "OpeningTags"]


def import_lichess_csv(db, stream, limit: int | None = None, min_rating: int = 0, max_rating: int = 4000) -> int:
    """Import puzzles from the lichess puzzle database CSV (https://database.lichess.org/#puzzles, CC0).

    Each row: PuzzleId,FEN,Moves,Rating,... where FEN is the position *before* the
    opponent's move and Moves starts with that move. Returns the number imported.
    """
    if isinstance(stream, str):
        stream = io.StringIO(stream)
    reader = csv.reader(stream)
    count = 0
    with db.transaction():
        for row in reader:
            if not row or row[0] == "PuzzleId":
                continue
            if len(row) < 4:
                continue
            ext_id, fen, moves, rating = row[0], row[1], row[2], row[3]
            try:
                rating_value = float(rating)
                rd = float(row[4]) if len(row) > 4 and row[4] else 150.0
                if not min_rating <= rating_value <= max_rating:
                    continue
                board = Board(fen)
                for uci in moves.split():
                    board.push(board.parse_uci(uci))
            except (ValueError, InvalidFenError, IllegalMoveError):
                continue
            themes = row[7] if len(row) > 7 else ""
            if db.add_puzzle(fen, moves, rating_value, "lichess", themes=themes, setup=True,
                             ext_id=f"lichess:{ext_id}", rd=max(50.0, min(rd, 350.0))):
                count += 1
                if limit and count >= limit:
                    break
    return count


def puzzle_json(row) -> dict:
    moves = row["moves"].split()
    board = Board(row["fen"])
    setup = moves[0] if row["setup"] else None
    if setup:
        board.push(board.parse_uci(setup))
    solution_len = len(moves) - (1 if setup else 0)
    return {
        "id": row["id"],
        "fen": row["fen"],
        "setup": setup,
        "color": COLOR_NAMES[board.turn],
        "rating": round(row["rating"]),
        "plays": row["plays"],
        "themes": [t for t in row["themes"].split() if t],
        "source": row["source"],
        "gameId": row["game_id"],
        "playerMoves": (solution_len + 1) // 2,
    }


def check_solution(row, played: list[str]) -> dict:
    """Validate the player's moves so far.

    Returns {"status": "continue", "reply": uci} while the line goes on, {"status": "win"}
    when solved, {"status": "fail", "expected": uci} on a wrong move.
    """
    moves = row["moves"].split()
    board = Board(row["fen"])
    solution = moves
    if row["setup"]:
        board.push(board.parse_uci(moves[0]))
        solution = moves[1:]
    if not played:
        return {"status": "continue", "reply": None}
    reply = None
    for k, uci in enumerate(played):
        idx = 2 * k
        if idx >= len(solution):
            return {"status": "fail", "expected": None}
        expected = solution[idx]
        try:
            move = board.parse_uci(uci)
        except (IllegalMoveError, ValueError):
            return {"status": "fail", "expected": expected}
        if move.uci() != expected:
            board.push(move)
            if board.is_checkmate():
                return {"status": "win"}
            return {"status": "fail", "expected": expected}
        board.push(move)
        if idx + 1 >= len(solution):
            return {"status": "win"}
        reply = solution[idx + 1]
        board.push(board.parse_uci(reply))
    return {"status": "continue", "reply": reply}


def solution_moves(row) -> list[str]:
    moves = row["moves"].split()
    return moves[1:] if row["setup"] else moves


def next_expected(row, played: list[str]) -> str | None:
    """The solution move expected after the player's (correct) moves so far, or None."""
    solution = solution_moves(row)
    for k, uci in enumerate(played):
        if 2 * k >= len(solution) or solution[2 * k] != uci:
            return None
    idx = 2 * len(played)
    return solution[idx] if idx < len(solution) else None


def pick(rows):
    return random.choice(rows) if rows else None
