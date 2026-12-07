"""Engine analysis of finished games: evaluations, accuracy, mistakes, and training positions."""

from __future__ import annotations

import asyncio
import logging

from ..core.board import BLACK, WHITE, Board
from ..rating import move_accuracy, win_percent
from ..uci import EngineError, Score, UciEngine

log = logging.getLogger("chesslab.analysis")

# Drops in winning percentage (mover's point of view) that mark a move.
JUDGMENTS = (("blunder", 15.0), ("mistake", 10.0), ("inaccuracy", 5.0))
MATE_CP = 10000


def eval_json(score: Score | None, turn: int) -> dict:
    """Engine score (side to move POV) -> {"cp"} or {"mate"} from White's POV."""
    if score is None:
        return {"cp": 0}
    if turn == BLACK:
        score = score.flipped()
    return {"mate": score.mate} if score.mate is not None else {"cp": score.cp or 0}


def eval_cp(entry: dict) -> int:
    """White-POV centipawns, mates mapped to +-MATE_CP."""
    if entry.get("mate") is not None:
        mate = entry["mate"]
        if mate == 0:
            return MATE_CP if entry.get("winner") == "white" else -MATE_CP
        return MATE_CP if mate > 0 else -MATE_CP
    return entry.get("cp", 0)


class EngineConfig:
    def __init__(self, command, options: dict | None = None, depth: int = 14, movetime: int | None = None,
                 name: str = "engine"):
        self.command = command
        self.options = options or {}
        self.depth = depth
        self.movetime = movetime
        self.name = name

    async def start(self) -> UciEngine:
        return await UciEngine.start(self.command, self.options)


def summarize(moves: list[str], evals: list[dict], initial_fen: str) -> dict:
    """Per-move judgments and per-side accuracy from a list of position evals (len = moves + 1)."""
    board = Board(initial_fen)
    per_move = []
    sides = {WHITE: {"acc": [], "loss": [], "inaccuracy": 0, "mistake": 0, "blunder": 0},
             BLACK: {"acc": [], "loss": [], "inaccuracy": 0, "mistake": 0, "blunder": 0}}
    for i, uci in enumerate(moves):
        mover = board.turn
        sign = 1 if mover == WHITE else -1
        before, after = evals[i], evals[i + 1]
        cp_before, cp_after = sign * eval_cp(before), sign * eval_cp(after)
        wp_before, wp_after = win_percent(cp_before), win_percent(cp_after)
        drop = max(0.0, wp_before - wp_after)
        accuracy = move_accuracy(wp_before, wp_after)
        judgment = None
        best = before.get("best")
        if best != uci:
            for name, threshold in JUDGMENTS:
                if drop >= threshold:
                    judgment = name
                    break
        side = sides[mover]
        side["acc"].append(accuracy)
        side["loss"].append(max(0, min(1000, cp_before) - max(-1000, min(1000, cp_after))))
        if judgment:
            side[judgment] += 1
        per_move.append({"judgment": judgment, "accuracy": round(accuracy, 1), "winDrop": round(drop, 1)})
        board.push(board.parse_uci(uci))
    summary = {}
    for color, name in ((WHITE, "white"), (BLACK, "black")):
        side = sides[color]
        n = len(side["acc"])
        summary[name] = {
            "accuracy": round(sum(side["acc"]) / n, 1) if n else None,
            "acpl": round(sum(side["loss"]) / n) if n else None,
            "inaccuracies": side["inaccuracy"], "mistakes": side["mistake"], "blunders": side["blunder"],
        }
    return {"moves": per_move, "summary": summary}


async def analyse_moves(config: EngineConfig, initial_fen: str, moves: list[str], progress=None) -> dict:
    """Evaluate every position of a game. progress(done, total) may be a coroutine function."""
    board = Board(initial_fen)
    boards = [board.copy()]
    for uci in moves:
        board.push(board.parse_uci(uci))
        boards.append(board.copy())
    engine = await config.start()
    evals = []
    try:
        for i, b in enumerate(boards):
            outcome = b.outcome(claim_draw=False)
            if outcome is not None:
                if outcome.termination == "checkmate":
                    entry = {"mate": 0, "winner": "white" if outcome.winner == WHITE else "black"}
                else:
                    entry = {"cp": 0}
                evals.append(entry)
            else:
                kwargs = {"depth": config.depth}
                if config.movetime:
                    kwargs["movetime"] = config.movetime
                result = await engine.go(initial_fen, moves[:i], **kwargs)
                entry = eval_json(result.info.score, b.turn)
                if result.bestmove:
                    try:
                        best = b.parse_uci(result.bestmove)
                        entry["best"] = best.uci()
                        entry["bestSan"] = b.san(best)
                        pv = []
                        pb = b.copy()
                        for text in result.info.pv[:10]:
                            mv = pb.parse_uci(text)
                            pv.append(pb.san(mv))
                            pb.push(mv)
                        entry["pv"] = pv
                    except ValueError:
                        pass
                entry["depth"] = result.info.depth
                evals.append(entry)
            if progress is not None:
                res = progress(i + 1, len(boards))
                if asyncio.iscoroutine(res):
                    await res
    finally:
        await engine.quit()
    data = {"evals": evals}
    data.update(summarize(moves, evals, initial_fen))
    return data


def mistake_positions(initial_fen: str, moves: list[str], data: dict) -> list[dict]:
    """Training positions where a player erred and the engine knew better."""
    board = Board(initial_fen)
    found = []
    for i, uci in enumerate(moves):
        info = data["moves"][i]
        before = data["evals"][i]
        mover = board.turn
        if info["judgment"] in ("mistake", "blunder") and before.get("best") and before["best"] != uci:
            sign = 1 if mover == WHITE else -1
            if win_percent(sign * eval_cp(before)) >= 30:
                found.append({"ply": i, "fen": board.fen(), "best": before["best"], "played": uci,
                              "color": mover, "judgment": info["judgment"]})
        board.push(board.parse_uci(uci))
    return found


class AnalysisService:
    """Runs game analyses in the background with limited parallelism."""

    def __init__(self, config: EngineConfig, max_parallel: int = 2):
        self.config = config
        self.semaphore = asyncio.Semaphore(max_parallel)
        self.running: dict[str, asyncio.Task] = {}
        self.progress: dict[str, tuple[int, int]] = {}

    def is_running(self, game_id: str) -> bool:
        return game_id in self.running

    def start(self, game_id: str, initial_fen: str, moves: list[str], on_progress, on_done) -> None:
        if game_id in self.running:
            return

        async def run():
            try:
                async with self.semaphore:
                    async def progress(done, total):
                        self.progress[game_id] = (done, total)
                        await on_progress(game_id, done, total)
                    data = await analyse_moves(self.config, initial_fen, moves, progress)
                await on_done(game_id, data, None)
            except (EngineError, OSError, ValueError) as exc:
                log.warning("analysis of %s failed: %s", game_id, exc)
                await on_done(game_id, None, str(exc))
            finally:
                self.running.pop(game_id, None)
                self.progress.pop(game_id, None)

        self.progress[game_id] = (0, len(moves) + 1)
        self.running[game_id] = asyncio.create_task(run())

    async def close(self) -> None:
        for task in list(self.running.values()):
            task.cancel()
        await asyncio.gather(*self.running.values(), return_exceptions=True)
