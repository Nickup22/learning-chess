"""Game review: engine evaluations, move classification, accuracy and training positions.

Moves are classified like on chess.com, measured in expected points: the mover's
winning chances (0..1, lichess model) with the engine's best move compared with the
chances after the move that was played.

    best        the engine's first choice
    excellent   loses at most 0.02
    good        loses at most 0.05
    inaccuracy  loses at most 0.10
    mistake     loses at most 0.20
    blunder     loses more
    book        a known opening position
    forced      the only legal move
    great       the only good move: the best move when the second best is much worse
    brilliant   a good piece sacrifice: a best or excellent move that leaves material en prise
    miss        a mistake or blunder that fails to punish the opponent's error without
                making things worse than before it

The first six thresholds follow the ones chess.com publishes. How chess.com finds
brilliant and great moves is not public; the rules above are ours.
"""

from __future__ import annotations

import asyncio
import logging

from ..core.board import BLACK, KING, PAWN, WHITE, Board
from ..openings import is_book, opening_of
from ..rating import move_accuracy, win_percent
from ..uci import EngineError, Score
from .engines import REVIEW, EngineService, EngineSpec

log = logging.getLogger("chesslab.analysis")

MATE_CP = 10000
CLASSES = ("brilliant", "great", "best", "excellent", "good", "book", "forced",
           "inaccuracy", "mistake", "miss", "blunder")
THRESHOLDS = (("excellent", 0.02), ("good", 0.05), ("inaccuracy", 0.10), ("mistake", 0.20))
JUDGMENT_OF = {"inaccuracy": "inaccuracy", "mistake": "mistake", "blunder": "blunder", "miss": "mistake"}
PIECE_VALUES = (0, 100, 300, 320, 500, 900, 0)
BOOK_MAX_PLY = 40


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


def expected(entry: dict | None, color: int) -> float:
    """Expected points (0..1) for `color` from a White-POV eval entry."""
    if entry is None:
        return 0.5
    sign = 1 if color == WHITE else -1
    return win_percent(sign * eval_cp(entry)) / 100.0


# -- material and sacrifices -----------------------------------------------------------

def _value(piece: int) -> int:
    return PIECE_VALUES[piece & 7]


def exchange_gain(board: Board, square: int) -> int:
    """Static exchange: material the side to move wins by capturing on `square`
    with its least valuable pieces first (0 if capturing does not pay)."""
    captures = [m for m in board.legal_moves() if m.to_sq == square]
    if not captures:
        return 0
    move = min(captures, key=lambda m: _value(board.squares[m.from_sq]))
    victim = board.squares[square]
    if not victim:
        return 0
    if victim & 7 == KING:
        return 0
    board.push(move)
    try:
        gain = _value(victim) + (PIECE_VALUES[move.promotion] - 100 if move.promotion else 0) - exchange_gain(board, square)
    finally:
        board.pop()
    return max(0, gain)


def material_at_risk(board: Board) -> int:
    """The most material the side to move can win right now by an exchange."""
    targets = {m.to_sq for m in board.legal_moves() if board.squares[m.to_sq]}
    return max((exchange_gain(board, sq) for sq in targets), default=0)


def is_sacrifice(board: Board, uci: str) -> bool:
    """Does the move (played from `board`) leave at least a piece's worth of material en prise?"""
    move = board.parse_uci(uci)
    moved = board.squares[move.from_sq]
    if moved & 7 == PAWN and not move.promotion:
        return False
    taken = _value(board.squares[move.to_sq]) if board.squares[move.to_sq] else 0
    board.push(move)
    try:
        if board.is_checkmate():
            return False
        risk = material_at_risk(board)
    finally:
        board.pop()
    return risk - taken >= 200


# -- classification ----------------------------------------------------------------------

def classify(board: Board, uci: str, before: dict, after: dict, *, ply: int = 0, legal_count: int | None = None,
             in_book: bool = False, opponent_loss: float = 0.0, earlier: dict | None = None) -> dict:
    """Classify one move.

    board: position before the move (left unchanged); before/after: White-POV evals of the
    positions before and after it (before may carry "best" and "second" from MultiPV 2);
    opponent_loss: expected points the opponent lost with the previous move;
    earlier: eval before the opponent's previous move (to recognise a miss).
    """
    mover = board.turn
    exp_best = expected(before, mover)
    exp_after = expected(after, mover)
    loss = max(0.0, exp_best - exp_after)
    best = before.get("best")
    legal_count = legal_count if legal_count is not None else len(board.legal_moves())

    if uci == best:
        cls = "best"
    else:
        cls = "blunder"
        for name, limit in THRESHOLDS:
            if loss <= limit:
                cls = name
                break
    if legal_count == 1:
        cls = "forced"
    elif in_book and cls not in ("mistake", "blunder"):
        cls = "book"   # theory, unless the "theory" simply loses (Fool's mate is a named line too)
    else:
        if cls in ("best", "excellent") and exp_after >= 0.45 and exp_best <= 0.97 and is_sacrifice(board, uci):
            cls = "brilliant"
        elif cls == "best" and before.get("second") is not None:
            exp_second = expected(before["second"], mover)
            if exp_best - exp_second >= 0.15 and exp_second <= 0.85:
                cls = "great"
        if cls in ("mistake", "blunder") and opponent_loss >= 0.10 and earlier is not None:
            # The opponent erred and we let it go, but are no worse off than before their error.
            if exp_after >= expected(earlier, mover) - 0.05:
                cls = "miss"
    return {"class": cls, "judgment": JUDGMENT_OF.get(cls), "loss": round(loss, 3),
            "accuracy": round(move_accuracy(exp_best * 100, exp_after * 100), 1),
            "winDrop": round(loss * 100, 1)}


def summarize(moves: list[str], evals: list[dict], initial_fen: str) -> dict:
    """Per-move classification and per-side accuracy from position evals (len = moves + 1)."""
    board = Board(initial_fen)
    fens = [board.fen()]
    per_move = []
    sides = {c: {"acc": [], "loss": [], "counts": dict.fromkeys(CLASSES, 0)} for c in (WHITE, BLACK)}
    still_book = True
    opponent_loss = 0.0
    for i, uci in enumerate(moves):
        mover = board.turn
        move = board.parse_uci(uci)
        board.push(move)
        in_book = still_book and i < BOOK_MAX_PLY and is_book(board)
        still_book = in_book
        board.pop()
        info = classify(board, uci, evals[i], evals[i + 1], ply=i, in_book=in_book, opponent_loss=opponent_loss,
                        earlier=evals[i - 1] if i > 0 else None)
        opponent_loss = info["loss"]
        side = sides[mover]
        side["acc"].append(info["accuracy"])
        sign = 1 if mover == WHITE else -1
        cp_before = max(-1000, min(1000, sign * eval_cp(evals[i])))
        cp_after = max(-1000, min(1000, sign * eval_cp(evals[i + 1])))
        side["loss"].append(max(0, cp_before - cp_after))
        side["counts"][info["class"]] += 1
        per_move.append(info)
        board.push(move)
        fens.append(board.fen())
    summary = {}
    for color, name in ((WHITE, "white"), (BLACK, "black")):
        side = sides[color]
        n = len(side["acc"])
        counts = side["counts"]
        summary[name] = {
            "accuracy": round(sum(side["acc"]) / n, 1) if n else None,
            "acpl": round(sum(side["loss"]) / n) if n else None,
            "counts": counts,
            "inaccuracies": counts["inaccuracy"], "mistakes": counts["mistake"] + counts["miss"],
            "blunders": counts["blunder"],
        }
    return {"moves": per_move, "summary": summary, "opening": opening_of(fens)}


def _line_san(board: Board, pv: list[str], limit: int = 10) -> list[str]:
    out = []
    b = board.copy()
    for text in pv[:limit]:
        try:
            mv = b.parse_uci(text)
        except ValueError:
            break
        out.append(b.san(mv))
        b.push(mv)
    return out


def describe_position(board: Board, result) -> dict:
    """Eval entry for a searched position: score, best move, PV and the second line if any."""
    entry = eval_json(result.info.score, board.turn)
    if result.bestmove:
        try:
            best = board.parse_uci(result.bestmove)
            entry["best"] = best.uci()
            entry["bestSan"] = board.san(best)
            entry["pv"] = _line_san(board, result.info.pv)
        except ValueError:
            pass
    second = result.lines.get(2)
    if second is not None and second.score is not None and second.pv:
        entry["second"] = eval_json(second.score, board.turn)
        entry["secondMove"] = second.pv[0]
    entry["depth"] = result.info.depth
    return entry


def terminal_entry(board: Board) -> dict | None:
    outcome = board.outcome(claim_draw=False)
    if outcome is None:
        return None
    if outcome.termination == "checkmate":
        return {"mate": 0, "winner": "white" if outcome.winner == WHITE else "black"}
    return {"cp": 0}


class ReviewSettings:
    def __init__(self, spec: EngineSpec, depth: int = 14, movetime: int | None = 3000, multipv: int = 2):
        self.spec = spec
        self.depth = depth
        self.movetime = movetime
        self.multipv = multipv

    @property
    def name(self) -> str:
        return self.spec.name


async def evaluate_position(engines: EngineService, settings: ReviewSettings, board: Board, priority: int,
                            label: str, depth: int | None = None, movetime: int | None = None) -> dict:
    entry = terminal_entry(board)
    if entry is not None:
        return entry
    options = {"MultiPV": settings.multipv} if settings.multipv > 1 else {}
    async with engines.engine(settings.spec, priority, label, options) as engine:
        result = await engine.go(board.fen(), (), depth=depth or settings.depth,
                                 movetime=movetime if movetime is not None else settings.movetime)
    return describe_position(board, result)


async def analyse_moves(engines: EngineService, settings: ReviewSettings, initial_fen: str, moves: list[str],
                        progress=None, label: str = "review", parallel: int | None = None) -> dict:
    """Evaluate every position of a game. progress(done, total) may be a coroutine function.

    Positions are independent searches, so they run side by side on up to `parallel`
    CPU slots (default: all of them). Each one is a separate low-priority job: a bot
    that has to move gets the next free slot ahead of the remaining positions.
    """
    board = Board(initial_fen)
    boards = [board.copy()]
    for uci in moves:
        board.push(board.parse_uci(uci))
        boards.append(board.copy())
    evals: list[dict | None] = [None] * len(boards)
    workers = max(1, min(parallel or engines.workers, len(boards)))
    queue = list(range(len(boards)))
    done = 0

    async def worker():
        nonlocal done
        while queue:
            i = queue.pop(0)
            evals[i] = await evaluate_position(engines, settings, boards[i], REVIEW, label)
            done += 1
            if progress is not None:
                res = progress(done, len(boards))
                if asyncio.iscoroutine(res):
                    await res

    tasks = [asyncio.create_task(worker()) for _ in range(workers)]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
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
        cls = info.get("class") or info.get("judgment")
        if cls in ("mistake", "blunder", "miss") and before.get("best") and before["best"] != uci:
            if expected(before, mover) >= 0.30:
                found.append({"ply": i, "fen": board.fen(), "best": before["best"], "played": uci,
                              "color": mover, "judgment": cls})
        board.push(board.parse_uci(uci))
    return found


class AnalysisService:
    """Game reviews, one after another (or a few at a time), each position queued at low priority."""

    def __init__(self, engines: EngineService, settings: ReviewSettings, parallel: int = 1):
        self.engines = engines
        self.settings = settings
        self.semaphore = asyncio.Semaphore(max(1, parallel))
        self.running: dict[str, asyncio.Task] = {}
        self.waiting: list[str] = []
        self.progress: dict[str, tuple[int, int]] = {}

    @property
    def config(self) -> ReviewSettings:
        return self.settings

    def is_running(self, game_id: str) -> bool:
        return game_id in self.running

    def queue_position(self, game_id: str) -> int:
        """0 = being analysed now, n = n-th in the queue."""
        return self.waiting.index(game_id) + 1 if game_id in self.waiting else 0

    def start(self, game_id: str, initial_fen: str, moves: list[str], on_progress, on_done) -> int:
        if game_id in self.running:
            return self.queue_position(game_id)

        async def run():
            try:
                async with self.semaphore:
                    if game_id in self.waiting:
                        self.waiting.remove(game_id)

                    async def progress(done, total):
                        self.progress[game_id] = (done, total)
                        await on_progress(game_id, done, total)
                    data = await analyse_moves(self.engines, self.settings, initial_fen, moves, progress,
                                               label=f"разбор {game_id}")
                await on_done(game_id, data, None)
            except (EngineError, OSError, ValueError) as exc:
                log.warning("analysis of %s failed: %s", game_id, exc)
                await on_done(game_id, None, str(exc))
            finally:
                self.running.pop(game_id, None)
                self.progress.pop(game_id, None)
                if game_id in self.waiting:
                    self.waiting.remove(game_id)

        self.progress[game_id] = (0, len(moves) + 1)
        self.waiting.append(game_id)
        self.running[game_id] = asyncio.create_task(run())
        return self.queue_position(game_id)

    async def close(self) -> None:
        for task in list(self.running.values()):
            task.cancel()
        await asyncio.gather(*self.running.values(), return_exceptions=True)
