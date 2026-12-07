"""Connect any UCI engine to a ChessLab server as a bot account.

    python -m chesslab bridge --url ws://localhost:8080/ws --token TOKEN --engine stockfish

The bridge speaks the ChessLab protocol (docs/PROTOCOL.md): it accepts challenges,
plays its games with the engine and reconnects when the connection drops.
"""

from __future__ import annotations

import asyncio
import logging
import random

from .net.websocket import ConnectionClosed, WebSocketError, connect
from .uci import EngineError, UciEngine, resolve_command

log = logging.getLogger("chesslab.bridge")


class EngineBridge:
    def __init__(self, url: str, token: str, engine_command, options: dict | None = None,
                 accept: str = "all", max_games: int = 2, challenge: str | None = None,
                 challenge_tc: str = "3+2", challenge_rated: bool = False, movetime: int | None = None):
        self.url = url
        self.token = token
        self.engine_command = resolve_command(engine_command)
        self.options = options or {}
        self.accept = accept          # all | casual | rated | none
        self.max_games = max_games
        self.challenge_target = challenge
        self.challenge_tc = challenge_tc
        self.challenge_rated = challenge_rated
        self.movetime = movetime
        self.ws = None
        self.me = None
        self.games: dict[str, dict] = {}       # id -> latest game state
        self.engines: dict[str, UciEngine] = {}
        self.thinking: dict[str, asyncio.Task] = {}
        self._stop = asyncio.Event()

    async def send(self, msg: dict) -> None:
        if self.ws is not None and not self.ws.closed:
            await self.ws.send_json(msg)

    async def run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            try:
                self.ws = await connect(self.url, headers={"Authorization": f"Bearer {self.token}"})
                delay = 1.0
                await self._loop()
            except (OSError, WebSocketError, ConnectionClosed, asyncio.TimeoutError) as exc:
                log.warning("connection problem: %s", exc)
            if self._stop.is_set():
                break
            log.info("reconnecting in %.0fs", delay)
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 60)
        await self.close()

    async def close(self) -> None:
        self._stop.set()
        for task in list(self.thinking.values()):
            task.cancel()
        engines = list(self.engines.values())
        self.engines.clear()
        for engine in engines:
            await engine.quit()
        if self.ws is not None:
            await self.ws.close()

    async def _loop(self) -> None:
        while True:
            msg = await self.ws.recv_json()
            if msg is None:
                return
            await self.handle(msg)

    async def handle(self, msg: dict) -> None:
        t = msg.get("t")
        if t == "welcome":
            self.me = msg.get("user")
            if self.me is None:
                log.error("token rejected by server")
                self._stop.set()
                await self.ws.close()
                return
            if not self.me.get("bot"):
                log.warning("%s is not a bot account - create one and upgrade it via /api/account/bot",
                            self.me["name"])
            log.info("connected as %s", self.me["name"])
            if self.challenge_target:
                await self.send({"t": "challenge", "to": self.challenge_target, "tc": self.challenge_tc,
                                 "rated": self.challenge_rated})
        elif t == "ongoing":
            for game in msg.get("games", []):
                await self._on_game_state(game)
        elif t == "challenges":
            for ch in msg.get("in", []):
                await self._on_challenge(ch)
        elif t == "challenge":
            await self._on_challenge(msg["challenge"])
        elif t in ("gameStart", "gameFull"):
            await self._on_game_state(msg["game"])
        elif t == "gameMove":
            game = self.games.get(msg.get("game"))
            if game is not None:
                game["moves"].append(msg["uci"])
                game["turn"] = msg["turn"]
                game["clock"] = msg.get("clock")
                game["fen"] = msg.get("fen")
                await self._maybe_move(game)
        elif t == "gameEnd":
            game_id = msg.get("game")
            if game_id in self.games:
                log.info("game %s over: %s (%s)", game_id, msg.get("result"), msg.get("status"))
                await self._forget(game_id)
                if self.challenge_target:
                    await asyncio.sleep(2)
                    await self.send({"t": "rematch", "game": game_id})
        elif t == "drawOffer":
            pass  # engines keep playing; override to accept draws
        elif t == "error":
            log.warning("server error: %s %s", msg.get("code"), msg.get("message"))

    async def _on_challenge(self, ch: dict) -> None:
        if self.me is None or ch["dest"]["id"] != self.me["id"]:
            return
        ok = (self.accept == "all" or (self.accept == "casual" and not ch["rated"])
              or (self.accept == "rated" and ch["rated"]))
        if ok and len(self.games) >= self.max_games:
            ok = False
        if ok:
            await self.send({"t": "acceptChallenge", "challenge": ch["id"]})
        else:
            await self.send({"t": "declineChallenge", "challenge": ch["id"], "reason": "later"})

    def _my_color(self, game: dict) -> str | None:
        if self.me is None:
            return None
        if game["white"]["id"] == self.me["id"]:
            return "white"
        if game["black"]["id"] == self.me["id"]:
            return "black"
        return None

    async def _on_game_state(self, game: dict) -> None:
        if game.get("status") != "started" or self._my_color(game) is None:
            return
        self.games[game["id"]] = game
        await self._maybe_move(game)

    async def _maybe_move(self, game: dict) -> None:
        color = self._my_color(game)
        if color is None or game.get("turn") != color:
            return
        task = self.thinking.get(game["id"])
        if task is not None and not task.done():
            return
        self.thinking[game["id"]] = asyncio.create_task(self._think(game, len(game["moves"])))

    async def _engine(self, game_id: str) -> UciEngine:
        engine = self.engines.get(game_id)
        if engine is None or not engine.running:
            engine = await UciEngine.start(self.engine_command, self.options)
            await engine.new_game()
            self.engines[game_id] = engine
        return engine

    async def _think(self, game: dict, ply: int) -> None:
        try:
            engine = await self._engine(game["id"])
            kwargs = {}
            clock = game.get("clock")
            if self.movetime:
                kwargs["movetime"] = self.movetime
            elif clock and clock.get("running"):
                inc = (game.get("tc") or {}).get("inc", 0) * 1000
                kwargs.update(wtime=clock["white"], btime=clock["black"], winc=inc, binc=inc)
            else:
                kwargs["movetime"] = 1000
            result = await engine.go(game["initialFen"], list(game["moves"]), **kwargs)
            if len(game["moves"]) != ply or game["id"] not in self.games:
                return
            if result.bestmove:
                await self.send({"t": "move", "game": game["id"], "move": result.bestmove})
            else:
                await self.send({"t": "resign", "game": game["id"]})
        except EngineError as exc:
            log.error("engine failed in game %s: %s", game["id"], exc)
            await self.send({"t": "resign", "game": game["id"]})

    async def _forget(self, game_id: str) -> None:
        self.games.pop(game_id, None)
        task = self.thinking.pop(game_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        engine = self.engines.pop(game_id, None)
        if engine is not None:
            await engine.quit()
