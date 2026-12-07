"""Built-in bots: server-side accounts played by UCI engines.

Every bot - our own Python engine or Stockfish or any other UCI program - goes
through the same UciEngine interface, so adding a new engine is one line of config.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field

from ..uci import EngineError, UciEngine, resolve_command

log = logging.getLogger("chesslab.bots")


@dataclass
class BotSpec:
    username: str
    description: str
    command: list
    options: dict = field(default_factory=dict)
    movetime: int | None = None      # fixed thinking time per move (ms)
    depth: int | None = None         # fixed depth
    use_clock: bool = True           # pass the game clock to the engine
    min_delay: float = 0.3           # seconds; feels less robotic against humans
    max_games: int = 32
    rating_hint: int | None = None

    def to_json(self) -> dict:
        return {"name": self.username, "description": self.description, "ratingHint": self.rating_hint}


def builtin_specs(stockfish: str | None = None, extra: dict | None = None,
                  include_builtin: bool = True) -> list[BotSpec]:
    own = resolve_command("builtin")
    specs = [] if not include_builtin else [
        BotSpec("RandomBot", "Ходит случайно. Идеален для самых первых партий.",
                own, {"Level": 0}, movetime=50, use_clock=False, rating_hint=400),
        BotSpec("Pawnling", "ChessLab, уровень 1: видит на полхода вперёд и часто зевает.",
                own, {"Level": 1}, movetime=300, use_clock=False, rating_hint=700),
        BotSpec("Knightly", "ChessLab, уровень 2: ловит простые тактики.",
                own, {"Level": 2}, movetime=500, use_clock=False, rating_hint=1000),
        BotSpec("Bishopric", "ChessLab, уровень 3: считает на три полухода.",
                own, {"Level": 3}, movetime=1000, use_clock=False, rating_hint=1300),
        BotSpec("Rookie-Pro", "ChessLab, уровень 4: глубже считает, почти не зевает.",
                own, {"Level": 4}, movetime=2000, use_clock=False, rating_hint=1500),
        BotSpec("ChessLab", "Встроенный движок на полной силе с контролем времени.",
                own, {"Level": 5}, use_clock=True, rating_hint=1700),
    ]
    if stockfish and include_builtin:
        # (skill level, depth limit, movetime) - similar in spirit to lichess AI levels.
        levels = [(0, 1, 50), (3, 2, 100), (6, 4, 150), (9, 6, 200), (12, 8, 300), (15, 12, 400),
                  (18, 16, 500), (20, None, None)]
        for i, (skill, depth, movetime) in enumerate(levels, 1):
            specs.append(BotSpec(
                f"Stockfish-{i}", f"Stockfish, уровень {i} из 8 (Skill Level {skill}).",
                [stockfish], {"Skill Level": skill, "Threads": 1, "Hash": 32},
                movetime=movetime, depth=depth, use_clock=movetime is None,
                rating_hint=[800, 1100, 1400, 1700, 2000, 2300, 2700, 3200][i - 1]))
    for name, command in (extra or {}).items():
        specs.append(BotSpec(name, f"UCI-движок: {command}", resolve_command(command), use_clock=True))
    return specs


class BotGame:
    """Runs one engine process for one bot in one game."""

    def __init__(self, spec: BotSpec, game_id: str, color: int):
        self.spec = spec
        self.game_id = game_id
        self.color = color
        self.engine: UciEngine | None = None
        self.task: asyncio.Task | None = None
        self.failures = 0

    async def ensure_engine(self) -> UciEngine:
        if self.engine is None or not self.engine.running:
            self.engine = await UciEngine.start(self.spec.command, self.spec.options)
            await self.engine.new_game()
        return self.engine

    async def think(self, game) -> str | None:
        """Choose a move for the current position of a LiveGame."""
        engine = await self.ensure_engine()
        started = time.monotonic()
        kwargs = {}
        if self.spec.movetime is not None:
            kwargs["movetime"] = self.spec.movetime
        if self.spec.depth is not None:
            kwargs["depth"] = self.spec.depth
        clock = game.clock_json()
        if clock is not None and self.spec.use_clock:
            kwargs.update(wtime=clock["white"], btime=clock["black"],
                          winc=game.tc.inc * 1000, binc=game.tc.inc * 1000)
            if not game.clock_running:  # first moves are free; don't burn time
                kwargs = {"movetime": 300}
        elif clock is not None:
            # Never think longer than a fraction of the remaining time.
            mine = clock["white" if self.color == 0 else "black"]
            if "movetime" in kwargs:
                kwargs["movetime"] = max(20, min(kwargs["movetime"], mine // 20))
        if not kwargs:
            kwargs["movetime"] = 1000
        result = await engine.go(game.initial_fen, game.moves, **kwargs)
        delay = self.spec.min_delay * random.uniform(0.6, 1.4) - (time.monotonic() - started)
        if delay > 0 and game.clock_running:
            mine = game.remaining(self.color) or 0
            delay = min(delay, mine / 1000 / 50)
        if delay > 0:
            await asyncio.sleep(delay)
        return result.bestmove

    async def close(self) -> None:
        if self.task is not None and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
        if self.engine is not None:
            await self.engine.quit()
            self.engine = None


class BotManager:
    def __init__(self, specs: list[BotSpec]):
        self.specs = {spec.username.lower(): spec for spec in specs}
        self.games: dict[tuple[str, int], BotGame] = {}

    def spec_for(self, username: str) -> BotSpec | None:
        return self.specs.get(username.lower())

    def active_games(self, username: str) -> int:
        return sum(1 for bg in self.games.values() if bg.spec.username.lower() == username.lower())

    def can_accept(self, username: str) -> bool:
        spec = self.spec_for(username)
        return spec is not None and self.active_games(username) < spec.max_games

    def attach(self, game, color: int) -> BotGame | None:
        spec = self.spec_for(game.players[color].name)
        if spec is None:
            return None
        bot_game = BotGame(spec, game.id, color)
        self.games[(game.id, color)] = bot_game
        return bot_game

    def get(self, game_id: str, color: int) -> BotGame | None:
        return self.games.get((game_id, color))

    async def detach_game(self, game_id: str) -> None:
        for color in (0, 1):
            bot_game = self.games.pop((game_id, color), None)
            if bot_game is not None:
                await bot_game.close()

    async def close(self) -> None:
        for key in list(self.games):
            bot_game = self.games.pop(key)
            await bot_game.close()

    async def play_turn(self, game, color: int, make_move) -> None:
        """Ask the engine for a move and submit it via make_move(uci). Retries once on engine failure."""
        bot_game = self.get(game.id, color)
        if bot_game is None or game.finished or game.turn != color:
            return
        ply = game.ply
        try:
            move = await bot_game.think(game)
        except (EngineError, OSError) as exc:
            log.warning("bot %s failed in game %s: %s", bot_game.spec.username, game.id, exc)
            bot_game.failures += 1
            if bot_game.engine is not None:
                await bot_game.engine.kill()
                bot_game.engine = None
            if bot_game.failures <= 2:
                return await self.play_turn(game, color, make_move)
            move = None
        if game.finished or game.ply != ply:
            return
        await make_move(move)
