"""Server-side bots: accounts played by UCI engines running on the server.

A bot account has profiles - levels or versions it can play at ("Stockfish, level 5",
"GPT-6, high effort"). The challenger picks one; the game shows it and every profile
has its own rating. Bots hosted elsewhere (see chesslab/bridge.py) declare their
profiles over the protocol; the ones below run on the server itself and all their
searches go through the EngineService queue, so they share the CPU politely.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from dataclasses import dataclass, field

from ..engine.search import MAX_LEVEL
from ..uci import EngineError
from .engines import MOVE, EngineService, EngineSpec

log = logging.getLogger("chesslab.bots")

PROFILE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
MAX_PROFILES = 24


@dataclass
class BotProfile:
    id: str
    name: str
    description: str = ""
    rating_hint: int | None = None
    options: dict = field(default_factory=dict)   # UCI options for this profile
    movetime: int | None = None                   # fixed thinking time per move (ms)
    depth: int | None = None                      # fixed depth
    use_clock: bool = False                       # let the engine manage the game clock
    think: tuple[float, float] = (0.4, 1.0)       # human-like pause before moving (s)

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description, "ratingHint": self.rating_hint}

    def ref(self) -> dict:
        return {"id": self.id, "name": self.name}


@dataclass
class BotSpec:
    username: str
    description: str
    engine: EngineSpec
    profiles: list[BotProfile] = field(default_factory=list)
    max_games: int = 16
    source: str = "builtin"       # builtin | cli (--bot) | file (bots.json)
    enabled: bool = True

    def profile(self, pid: str | None) -> BotProfile | None:
        if not self.profiles:
            return None
        if pid is None:
            return self.default_profile
        for p in self.profiles:
            if p.id == pid:
                return p
        return None

    @property
    def default_profile(self) -> BotProfile | None:
        if not self.profiles:
            return None
        return self.profiles[min(len(self.profiles) - 1, len(self.profiles) // 3)]


# Built-in engine levels: (name, description, rating hint). Hints come from calibration
# matches between neighbouring levels; real ratings settle from games against people.
CHESSLAB_LEVELS = {
    0: ("Случайные ходы", "Ходит наугад. Для самой первой партии и проверки правил.", 250),
    1: ("Уровень 1", "Только учится: хватает всё, что плохо лежит, и часто зевает сам.", 400),
    2: ("Уровень 2", "Видит взятия, но не замечает, что фигуру можно отыграть.", 475),
    3: ("Уровень 3", "Реже отдаёт фигуры просто так, но легко пропускает угрозы.", 550),
    4: ("Уровень 4", "Зевает заметно реже и иногда находит простой удар.", 625),
    5: ("Уровень 5", "Аккуратнее, но всё ещё думает на один ход.", 675),
    6: ("Уровень 6", "Начинает видеть ваш ответ на свой ход.", 725),
    7: ("Уровень 7", "Ловит простые вилки и связки.", 800),
    8: ("Уровень 8", "Редко отдаёт материал и наказывает зевки.", 850),
    9: ("Уровень 9", "Крепкий любитель.", 950),
    10: ("Уровень 10", "Почти не ошибается в простой тактике.", 1025),
    11: ("Уровень 11", "Считает на три полухода.", 1100),
    12: ("Уровень 12", "Уверенно играет тактику.", 1200),
    13: ("Уровень 13", "Клубный игрок.", 1275),
    14: ("Уровень 14", "Редкие неточности.", 1400),
    15: ("Уровень 15", "Всегда лучший ход на три полухода.", 1475),
    16: ("Уровень 16", "Всегда лучший ход на четыре полухода.", 1575),
    MAX_LEVEL: ("Полная сила", "Встроенный движок на полной силе, сам распределяет время.", 1700),
}

# Stockfish levels similar in spirit to lichess AI levels: (Skill Level, depth, movetime ms).
STOCKFISH_LEVELS = [(0, 1, 50), (3, 2, 100), (6, 4, 150), (9, 6, 200), (12, 8, 300), (15, 12, 400),
                    (18, 16, 500), (20, None, None)]
STOCKFISH_HINTS = [800, 1100, 1400, 1700, 2000, 2300, 2700, 3200]


def builtin_specs(stockfish: str | None = None, extra: dict | None = None,
                  include_builtin: bool = True) -> list[BotSpec]:
    specs = []
    if include_builtin:
        profiles = []
        for level, (name, description, hint) in CHESSLAB_LEVELS.items():
            top = level == MAX_LEVEL
            profiles.append(BotProfile(
                str(level), name, description, hint, {"Level": level}, use_clock=top,
                think=(0.2, 0.5) if top else (0.5, 1.4)))
        specs.append(BotSpec(
            "ChessLab", "Встроенный движок ChessLab на чистом Python: от новичка до клубного игрока.",
            EngineSpec.of("ChessLab", "builtin"), profiles))
    if stockfish and include_builtin:
        profiles = []
        for i, (skill, depth, movetime) in enumerate(STOCKFISH_LEVELS, 1):
            profiles.append(BotProfile(
                str(i), f"Уровень {i}", f"Stockfish, Skill Level {skill}" + (f", глубина {depth}" if depth else ""),
                STOCKFISH_HINTS[i - 1], {"Skill Level": skill}, movetime=movetime, depth=depth,
                use_clock=movetime is None, think=(0.3, 0.9) if i < 8 else (0.1, 0.3)))
        specs.append(BotSpec("Stockfish", "Сильнейший открытый движок. Восемь уровней силы.",
                             EngineSpec.of("Stockfish", [stockfish], {"Threads": 1, "Hash": 16}), profiles))
    for name, command in (extra or {}).items():
        specs.append(BotSpec(name, f"UCI-движок: {command}", EngineSpec.of(name, command),
                             [BotProfile("default", "Обычный", use_clock=True, think=(0.0, 0.0))], source="cli"))
    return specs


def validate_profiles(items) -> list[dict]:
    """Profiles declared by an external bot: [{"id", "name", "description"?, "ratingHint"?}]."""
    if not isinstance(items, list) or len(items) > MAX_PROFILES:
        raise ValueError(f"profiles must be a list of at most {MAX_PROFILES}")
    seen, result = set(), []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each profile must be an object")
        pid = item.get("id")
        if not isinstance(pid, str) or not PROFILE_ID.match(pid) or pid in seen:
            raise ValueError(f"bad profile id {pid!r}")
        seen.add(pid)
        name = item.get("name") or pid
        if not isinstance(name, str):
            raise ValueError("profile name must be a string")
        description = item.get("description") or ""
        hint = item.get("ratingHint")
        result.append({"id": pid, "name": name.strip()[:40] or pid,
                       "description": str(description).strip()[:200],
                       "ratingHint": int(hint) if isinstance(hint, (int, float)) and 0 < hint < 4000 else None})
    return result


class BotGame:
    """One server-side bot playing one side of one game."""

    def __init__(self, spec: BotSpec, profile: BotProfile | None, game_id: str, color: int):
        self.spec = spec
        self.profile = profile or BotProfile("default", "Обычный", use_clock=True)
        self.game_id = game_id
        self.color = color
        self.task: asyncio.Task | None = None
        self.failures = 0

    def _limits(self, game) -> dict:
        p = self.profile
        kwargs = {}
        if p.movetime is not None:
            kwargs["movetime"] = p.movetime
        if p.depth is not None:
            kwargs["depth"] = p.depth
        clock = game.clock_json()
        if clock is not None and p.use_clock:
            if not game.clock_running:  # the first moves are free; don't burn thinking time
                return {"movetime": 300}
            kwargs.update(wtime=clock["white"], btime=clock["black"],
                          winc=game.tc.inc * 1000, binc=game.tc.inc * 1000)
        elif clock is not None and "movetime" in kwargs:
            mine = clock["white" if self.color == 0 else "black"]
            kwargs["movetime"] = max(20, min(kwargs["movetime"], mine // 20))
        if not kwargs:
            kwargs["movetime"] = 1000
        return kwargs

    async def think(self, game, engines: EngineService) -> str | None:
        """Choose a move for the current position of a LiveGame."""
        started = time.monotonic()
        label = f"{self.spec.username} · {self.profile.name} · {game.id}"
        async with engines.engine(self.spec.engine, MOVE, label, self.profile.options) as engine:
            result = await engine.go(game.initial_fen, game.moves, **self._limits(game))
        # A short human-like pause, outside the CPU slot. Never more than a sliver of the clock.
        lo, hi = self.profile.think
        if game.players[self.color ^ 1].bot:
            lo = hi = 0.0   # no theatre for other engines
        delay = random.uniform(lo, hi) - (time.monotonic() - started)
        if delay > 0 and game.clock_running:
            delay = min(delay, (game.remaining(self.color) or 0) / 1000 / 40)
        if delay > 0:
            await asyncio.sleep(delay)
        return result.bestmove

    def cancel(self) -> None:
        if self.task is not None and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()


class BotManager:
    def __init__(self, specs: list[BotSpec], engines: EngineService):
        self.specs = {spec.username.lower(): spec for spec in specs}
        self.engines = engines
        self.games: dict[tuple[str, int], BotGame] = {}

    def spec_for(self, username: str) -> BotSpec | None:
        return self.specs.get(username.lower())

    def active_games(self, username: str) -> int:
        return sum(1 for bg in self.games.values() if bg.spec.username.lower() == username.lower())

    def can_accept(self, username: str) -> bool:
        spec = self.spec_for(username)
        return spec is not None and self.active_games(username) < spec.max_games

    def attach(self, game, color: int) -> BotGame | None:
        player = game.players[color]
        spec = self.spec_for(player.name)
        if spec is None:
            return None
        profile = spec.profile(player.profile["id"] if player.profile else None)
        bot_game = BotGame(spec, profile, game.id, color)
        self.games[(game.id, color)] = bot_game
        return bot_game

    def get(self, game_id: str, color: int) -> BotGame | None:
        return self.games.get((game_id, color))

    def cancel_thinking(self, game_id: str) -> None:
        for color in (0, 1):
            bot_game = self.games.get((game_id, color))
            if bot_game is not None:
                bot_game.cancel()

    async def detach_game(self, game_id: str) -> None:
        for color in (0, 1):
            bot_game = self.games.pop((game_id, color), None)
            if bot_game is not None:
                bot_game.cancel()

    async def close(self) -> None:
        for key in list(self.games):
            self.games.pop(key).cancel()

    async def play_turn(self, game, color: int, make_move) -> None:
        """Ask the engine for a move and submit it via make_move(uci). Retries on engine failure."""
        bot_game = self.get(game.id, color)
        if bot_game is None or game.finished or game.turn != color:
            return
        ply = game.ply
        move = None
        while True:
            try:
                move = await bot_game.think(game, self.engines)
                break
            except (EngineError, OSError) as exc:
                log.warning("bot %s failed in game %s: %s", bot_game.spec.username, game.id, exc)
                bot_game.failures += 1
                if bot_game.failures > 2 or game.finished or game.ply != ply:
                    break
        if game.finished or game.ply != ply:
            return
        await make_move(move)
