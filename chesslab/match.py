"""Engine-vs-engine matches without a server: the workbench for experimental engines.

    python -m chesslab match "builtin" "stockfish" --games 10 --tc 10+0.1 \\
        --opt2 "Skill Level=3" --pgn out.pgn
"""

from __future__ import annotations

import asyncio
import random
import time

from .core.board import STARTING_FEN, Board
from .core.pgn import format_clock, game_from_moves, read_games, write_pgn
from .rating import match_stats
from .uci import EngineError, UciEngine


def parse_tc(text: str) -> tuple[float, float]:
    """'10+0.1' -> (10 s, 0.1 s): seconds, not minutes, as usual in engine testing."""
    base, _, inc = text.partition("+")
    return float(base), float(inc or 0)


def load_openings(path: str | None, plies: int = 8) -> list[tuple[str, list[str]]]:
    """Openings from a PGN (first `plies` moves of each game) or EPD/FEN file (one position per line)."""
    if not path:
        return [(STARTING_FEN, [])]
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    if path.lower().endswith(".pgn"):
        openings = []
        for game in read_games(text):
            if hasattr(game, "moves") and game.moves:
                openings.append((game.initial_fen, [m.uci() for m in game.moves[:plies]]))
        return openings or [(STARTING_FEN, [])]
    openings = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 4:
            fen = " ".join(fields[:4]) + " 0 1"
            try:
                openings.append((Board(fen).fen(), []))
            except ValueError:
                continue
    return openings or [(STARTING_FEN, [])]


async def play_game(white: UciEngine, black: UciEngine, fen: str, opening: list[str], base: float, inc: float,
                    max_plies: int = 600, verbose: bool = False):
    """Play one game with wall-clock time control. Returns (result, termination, moves, clocks)."""
    board = Board(fen)
    for uci in opening:
        board.push(board.parse_uci(uci))
    moves = list(opening)
    clocks_log = [None] * len(opening)
    clock = [base * 1000, base * 1000]
    engines = (white, black)
    await white.new_game()
    await black.new_game()
    while True:
        outcome = board.outcome(claim_draw=True)
        if outcome is not None:
            return outcome.result, outcome.termination, moves, clocks_log
        if len(moves) >= max_plies:
            return "1/2-1/2", "max plies", moves, clocks_log
        side = board.turn
        started = time.monotonic()
        try:
            result = await engines[side].go(fen, moves, wtime=clock[0], btime=clock[1], winc=inc * 1000,
                                            binc=inc * 1000, timeout=clock[side] / 1000 + 5)
        except EngineError as exc:
            return ("0-1" if side == 0 else "1-0"), f"engine error: {exc}", moves, clocks_log
        clock[side] -= (time.monotonic() - started) * 1000
        if clock[side] <= 0:
            loser_wins = not board.has_mating_material(side ^ 1)
            return ("1/2-1/2" if loser_wins else ("0-1" if side == 0 else "1-0")), "time forfeit", moves, clocks_log
        clock[side] += inc * 1000
        try:
            move = board.parse_uci(result.bestmove or "")
        except ValueError:
            return ("0-1" if side == 0 else "1-0"), f"illegal move {result.bestmove}", moves, clocks_log
        board.push(move)
        moves.append(move.uci())
        clocks_log.append(int(clock[side]))
        if verbose:
            print(f"  {len(moves):3d}. {move.uci()} ({result.info.score}) {clock[0] / 1000:.1f}s {clock[1] / 1000:.1f}s")


def _parse_options(items) -> dict:
    options = {}
    for item in items or []:
        name, _, value = item.partition("=")
        options[name.strip()] = value.strip()
    return options


async def run_match(cmd1: str, cmd2: str, games: int = 10, tc: str = "10+0.1", opts1=None, opts2=None,
                    openings: str | None = None, pgn_path: str | None = None, seed: int | None = None,
                    verbose: bool = False) -> dict:
    base, inc = parse_tc(tc)
    rng = random.Random(seed)
    book = load_openings(openings)
    e1 = await UciEngine.start(cmd1, _parse_options(opts1))
    e2 = await UciEngine.start(cmd2, _parse_options(opts2))
    score = {"w": 0, "d": 0, "l": 0}   # from engine 1's point of view
    pgn_chunks = []
    try:
        opening = rng.choice(book)
        for i in range(games):
            if i % 2 == 0:
                opening = rng.choice(book)   # each opening is played with both colors
            e1_white = i % 2 == 0
            white, black = (e1, e2) if e1_white else (e2, e1)
            result, termination, moves, clocks = await play_game(white, black, opening[0], opening[1], base, inc,
                                                                 verbose=verbose)
            if result == "1/2-1/2":
                score["d"] += 1
            elif (result == "1-0") == e1_white:
                score["w"] += 1
            else:
                score["l"] += 1
            stats = match_stats(score["w"], score["d"], score["l"])
            print(f"game {i + 1}/{games}: {white.name} - {black.name} {result} ({termination})  "
                  f"score {score['w']}-{score['d']}-{score['l']}  elo {stats['elo']:+.0f} ± {stats['error']:.0f}")
            headers = {"Event": "ChessLab engine match", "Site": "local", "Date": time.strftime("%Y.%m.%d"),
                       "Round": str(i + 1), "White": white.name, "Black": black.name, "Result": result,
                       "TimeControl": f"{base:g}+{inc:g}", "Termination": termination}
            comments = {j + 1: f"[%clk {format_clock(ms)}]" for j, ms in enumerate(clocks) if ms is not None}
            pgn_chunks.append(write_pgn(game_from_moves(moves, headers, opening[0], comments)))
    finally:
        await e1.quit()
        await e2.quit()
    if pgn_path:
        with open(pgn_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(pgn_chunks))
    stats = match_stats(score["w"], score["d"], score["l"])
    stats.update(score)
    return stats
