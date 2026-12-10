"""Asynchronous client for UCI chess engines (Stockfish, Lc0, our own engine, ...).

    engine = await UciEngine.start(["stockfish"], options={"Threads": 2})
    result = await engine.go(fen, moves=["e2e4"], depth=18)
    print(result.bestmove, result.info.score)
    await engine.quit()
"""

from __future__ import annotations

import asyncio
import logging
import shlex
import shutil
import sys
from dataclasses import dataclass, field

log = logging.getLogger("chesslab.uci")

MATE_SCORE = 100_000


class EngineError(RuntimeError):
    pass


class EngineTimeout(EngineError):
    pass


@dataclass
class Score:
    """Engine score from the point of view of the side to move."""

    cp: int | None = None
    mate: int | None = None
    bound: str | None = None  # "lower", "upper" or None

    def value(self) -> int:
        """Comparable centipawn value (mates mapped near +-MATE_SCORE)."""
        if self.mate is not None:
            return (MATE_SCORE - abs(self.mate)) * (1 if self.mate > 0 else -1) if self.mate else -MATE_SCORE
        return self.cp or 0

    def flipped(self) -> "Score":
        return Score(-self.cp if self.cp is not None else None,
                     -self.mate if self.mate is not None else None, self.bound)

    def to_json(self) -> dict:
        return {"mate": self.mate} if self.mate is not None else {"cp": self.cp}

    def __str__(self) -> str:
        if self.mate is not None:
            return f"#{self.mate}"
        return f"{(self.cp or 0) / 100:+.2f}"


@dataclass
class Info:
    depth: int = 0
    seldepth: int = 0
    multipv: int = 1
    score: Score | None = None
    nodes: int = 0
    nps: int = 0
    time_ms: int = 0
    pv: list = field(default_factory=list)
    hashfull: int = 0
    string: str = ""


@dataclass
class GoResult:
    bestmove: str | None
    ponder: str | None
    info: Info                       # last info for multipv 1
    lines: dict = field(default_factory=dict)  # multipv -> Info


def parse_info(line: str) -> Info | None:
    tokens = line.split()
    if not tokens or tokens[0] != "info":
        return None
    info = Info()
    i = 1
    while i < len(tokens):
        key = tokens[i]
        try:
            if key in ("depth", "seldepth", "multipv", "nodes", "nps", "time", "hashfull"):
                value = int(tokens[i + 1])
                setattr(info, {"time": "time_ms"}.get(key, key), value)
                i += 2
            elif key == "score":
                kind, value = tokens[i + 1], int(tokens[i + 2])
                info.score = Score(cp=value) if kind == "cp" else Score(mate=value)
                i += 3
                if i < len(tokens) and tokens[i] in ("lowerbound", "upperbound"):
                    info.score.bound = tokens[i][:5]
                    i += 1
            elif key == "pv":
                info.pv = tokens[i + 1:]
                break
            elif key == "string":
                info.string = " ".join(tokens[i + 1:])
                break
            elif key in ("currmove", "currmovenumber", "tbhits", "cpuload", "sbhits", "refutation", "currline"):
                i += 2
            else:
                i += 1
        except (IndexError, ValueError):
            break
    return info


def uci_value(value) -> str:
    """Option value as sent to the engine."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def resolve_command(command) -> list[str]:
    """Accept "stockfish", "/path/engine --flag" or a list; "builtin" = our own engine."""
    if isinstance(command, (list, tuple)):
        return list(command)
    if command in ("builtin", "chesslab"):
        return [sys.executable, "-m", "chesslab.engine"]
    return shlex.split(command)


def find_stockfish() -> str | None:
    for name in ("stockfish", "/usr/games/stockfish", "/usr/local/bin/stockfish", "/opt/homebrew/bin/stockfish"):
        path = shutil.which(name)
        if path:
            return path
    return None


class UciEngine:
    def __init__(self, command: list[str]):
        self.command = command
        self.proc: asyncio.subprocess.Process | None = None
        self.name = command[0]
        self.author = ""
        self.options: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._searching = False
        self.job_options: dict[str, str] = {}   # per-job options currently set (see EnginePool)
        self.broken = False                      # protocol state unknown: do not reuse

    @classmethod
    async def start(cls, command, options: dict | None = None, timeout: float = 15.0) -> "UciEngine":
        engine = cls(resolve_command(command))
        try:
            engine.proc = await asyncio.create_subprocess_exec(
                *engine.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=1 << 20)
        except OSError as exc:
            raise EngineError(f"cannot start engine {engine.command!r}: {exc}") from exc
        try:
            await engine._send("uci")
            while True:
                line = await engine._readline(timeout)
                if line == "uciok":
                    break
                if line.startswith("id name "):
                    engine.name = line[8:].strip()
                elif line.startswith("id author "):
                    engine.author = line[10:].strip()
                elif line.startswith("option name "):
                    engine._parse_option(line)
            for name, value in (options or {}).items():
                await engine.set_option(name, value)
            await engine.isready(timeout)
        except BaseException:
            await engine.kill()
            raise
        return engine

    def _parse_option(self, line: str) -> None:
        rest = line[len("option name "):]
        name, _, spec = rest.partition(" type ")
        parts = spec.split()
        opt = {"type": parts[0] if parts else "string"}
        for key in ("default", "min", "max"):
            if key in parts:
                idx = parts.index(key)
                opt[key] = parts[idx + 1] if idx + 1 < len(parts) else ""
        if "var" in parts:
            opt["vars"] = [parts[i + 1] for i, p in enumerate(parts[:-1]) if p == "var"]
        self.options[name.strip()] = opt

    async def _send(self, line: str) -> None:
        if not self.proc or self.proc.returncode is not None or self.proc.stdin is None:
            raise EngineError("engine is not running")
        if "\n" in line or "\r" in line:
            # One command per line: a line break in an option or a position would smuggle in a second command.
            raise EngineError("refusing to send a command that contains a line break")
        log.debug("%s << %s", self.name, line)
        try:
            self.proc.stdin.write((line + "\n").encode())
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise EngineError(f"engine pipe closed: {exc}") from exc

    async def _readline(self, timeout: float | None) -> str:
        assert self.proc and self.proc.stdout
        try:
            raw = await asyncio.wait_for(self.proc.stdout.readline(), timeout)
        except asyncio.TimeoutError:
            raise EngineTimeout(f"engine {self.name} timed out") from None
        if not raw:
            raise EngineError(f"engine {self.name} exited")
        line = raw.decode(errors="replace").strip()
        log.debug("%s >> %s", self.name, line)
        return line

    async def isready(self, timeout: float = 15.0) -> None:
        await self._send("isready")
        while (await self._readline(timeout)) != "readyok":
            pass

    async def set_option(self, name: str, value) -> None:
        if value is None:
            await self._send(f"setoption name {name}")
        else:
            await self._send(f"setoption name {name} value {uci_value(value)}")

    async def configure(self, options: dict) -> None:
        async with self._lock:
            for name, value in options.items():
                await self.set_option(name, value)
            await self.isready()

    async def new_game(self) -> None:
        async with self._lock:
            await self._send("ucinewgame")
            await self.isready()

    async def go(self, fen: str | None = None, moves=(), *, wtime=None, btime=None, winc=None, binc=None,
                 movestogo=None, movetime=None, depth=None, nodes=None, infinite=False,
                 on_info=None, timeout: float | None = None) -> GoResult:
        """Search a position and return the best move.

        Times are in milliseconds. on_info(Info) is called for every info line with a score.
        """
        async with self._lock:
            position = "position " + (f"fen {fen}" if fen else "startpos")
            if moves:
                position += " moves " + " ".join(moves)
            await self._send(position)
            cmd = ["go"]
            for key, val in (("wtime", wtime), ("btime", btime), ("winc", winc), ("binc", binc),
                             ("movestogo", movestogo), ("movetime", movetime), ("depth", depth), ("nodes", nodes)):
                if val is not None:
                    cmd += [key, str(int(max(0, val)))]
            if infinite:
                cmd.append("infinite")
            await self._send(" ".join(cmd))
            self._searching = True
            if timeout is None and not infinite:
                if movetime:
                    timeout = movetime / 1000 + 10
                elif wtime is not None or btime is not None:
                    timeout = max(wtime or 0, btime or 0) / 1000 + 10
                else:
                    timeout = 300.0
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout if timeout else None
            last = Info()
            lines: dict[int, Info] = {}
            stop_sent = False
            try:
                while True:
                    remaining = None if deadline is None else max(0.01, deadline - loop.time())
                    try:
                        line = await self._readline(remaining)
                    except EngineTimeout:
                        if stop_sent:
                            raise
                        await self._send("stop")
                        stop_sent = True
                        deadline = loop.time() + 5
                        continue
                    if line.startswith("bestmove"):
                        parts = line.split()
                        best = parts[1] if len(parts) > 1 and parts[1] not in ("(none)", "0000") else None
                        ponder = parts[3] if len(parts) > 3 and parts[2] == "ponder" else None
                        return GoResult(best, ponder, lines.get(1, last), lines)
                    if line.startswith("info"):
                        info = parse_info(line)
                        if info is not None and info.score is not None:
                            lines[info.multipv] = info
                            if info.multipv == 1:
                                last = info
                            if on_info is not None:
                                res = on_info(info)
                                if asyncio.iscoroutine(res):
                                    await res
            except asyncio.CancelledError:
                # Leave the process reusable: stop the search and consume its bestmove.
                if not await self._abandon_search():
                    self.broken = True
                raise
            except BaseException:
                self.broken = True
                raise
            finally:
                self._searching = False

    async def _abandon_search(self) -> bool:
        async def drain():
            await self._send("stop")
            while not (await self._readline(2)).startswith("bestmove"):
                pass
        try:
            await asyncio.wait_for(drain(), 3)
            return True
        except BaseException:  # noqa: BLE001 - includes a second cancellation
            return False

    async def stop(self) -> None:
        """Ask a running search (e.g. infinite analysis) to finish."""
        if self._searching:
            await self._send("stop")

    @property
    def searching(self) -> bool:
        return self._searching

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def quit(self) -> None:
        if not self.running:
            return
        try:
            if self._searching:
                await self._send("stop")
            await self._send("quit")
            await asyncio.wait_for(self.proc.wait(), 2)
        except (EngineError, asyncio.TimeoutError, ProcessLookupError):
            await self.kill()
        except BaseException:
            # Cancelled while shutting down: never let the process outlive us.
            if self.proc.returncode is None:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
            raise

    async def kill(self) -> None:
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.kill()
                await self.proc.wait()
            except ProcessLookupError:
                pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.quit()
