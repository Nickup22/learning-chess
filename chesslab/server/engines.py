"""Engine work scheduling for small servers (a Raspberry Pi 5 is the reference machine).

Every engine search the server runs - bot moves, hints, the analysis board, game
reviews - goes through one EngineService:

* a Scheduler hands out a fixed number of CPU slots (one search = one slot = one core),
  most urgent work first: a bot whose clock is running never waits behind a game review;
* long, interruptible searches (the analysis board) are asked to stop early when
  something more urgent is waiting and every slot is busy;
* an EnginePool keeps a few warm engine processes per engine and reuses them, so a
  bot move does not pay for starting Stockfish or Python every time, while idle
  processes are closed after a while to give the memory back.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import logging
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from ..uci import UciEngine, resolve_command, uci_value

log = logging.getLogger("chesslab.engines")

# Lower value = more urgent.
MOVE = 0      # a server-side bot has to move (its clock may be running)
ASSIST = 1    # a person is waiting for a hint, a threat or a quick evaluation
EVAL = 2      # analysis board (interruptible)
REVIEW = 3    # full game review, runs in the background
PRIORITY_NAMES = {MOVE: "move", ASSIST: "assist", EVAL: "eval", REVIEW: "review"}


def default_workers() -> int:
    """Leave one core for the server process itself."""
    return max(1, (os.cpu_count() or 2) - 1)


@dataclass
class EngineSpec:
    """How to start an engine: command plus options set once per process."""

    name: str
    command: list
    options: dict = field(default_factory=dict)

    @classmethod
    def of(cls, name: str, command, options: dict | None = None) -> "EngineSpec":
        return cls(name, resolve_command(command), dict(options or {}))

    @property
    def key(self) -> tuple:
        return tuple(self.command), tuple(sorted((k, str(v)) for k, v in self.options.items()))


class Job:
    __slots__ = ("priority", "label", "seq", "future", "preempt", "preempted", "started")

    def __init__(self, priority: int, label: str, seq: int):
        self.priority = priority
        self.label = label
        self.seq = seq
        self.future: asyncio.Future | None = None
        self.preempt = None          # callable that makes the holder finish early
        self.preempted = False
        self.started: float | None = None

    def __lt__(self, other: "Job") -> bool:
        return (self.priority, self.seq) < (other.priority, other.seq)


class Scheduler:
    """A priority queue of CPU slots."""

    def __init__(self, slots: int):
        self.slots = max(1, int(slots))
        self.running: set[Job] = set()
        self.waiting: list[Job] = []
        self._seq = itertools.count()
        self.completed = 0
        self.preemptions = 0

    @asynccontextmanager
    async def slot(self, priority: int, label: str = ""):
        job = Job(priority, label, next(self._seq))
        if len(self.running) < self.slots and not self._has_waiter_at_least(priority):
            self._grant(job)
        else:
            job.future = asyncio.get_running_loop().create_future()
            heapq.heappush(self.waiting, job)
            self._maybe_preempt()
            try:
                await job.future
            except BaseException:
                if job in self.running:      # granted and cancelled in the same breath
                    self._release(job)
                else:
                    self._discard_waiter(job)
                raise
        try:
            yield job
        finally:
            self._release(job)

    def _has_waiter_at_least(self, priority: int) -> bool:
        return bool(self.waiting) and self.waiting[0].priority <= priority

    def _grant(self, job: Job) -> None:
        job.started = time.monotonic()
        self.running.add(job)
        if job.future is not None and not job.future.done():
            job.future.set_result(None)

    def _release(self, job: Job) -> None:
        if job not in self.running:
            return
        self.running.discard(job)
        self.completed += 1
        while self.waiting and len(self.running) < self.slots:
            nxt = heapq.heappop(self.waiting)
            if nxt.future is not None and nxt.future.done():
                continue  # cancelled while queued
            self._grant(nxt)
        self._maybe_preempt()

    def _discard_waiter(self, job: Job) -> None:
        try:
            self.waiting.remove(job)
            heapq.heapify(self.waiting)
        except ValueError:
            pass

    def _maybe_preempt(self) -> None:
        """If urgent work waits and every slot is busy, stop the least urgent interruptible job."""
        if not self.waiting or len(self.running) < self.slots:
            return
        urgent = self.waiting[0].priority
        victims = [j for j in self.running if j.preempt is not None and not j.preempted and j.priority > urgent]
        if not victims:
            return
        victim = max(victims, key=lambda j: (j.priority, -j.seq))
        victim.preempted = True
        self.preemptions += 1
        try:
            result = victim.preempt()
            if asyncio.iscoroutine(result):
                task = asyncio.ensure_future(result)
                task.add_done_callback(lambda t: t.cancelled() or t.exception())
        except Exception:  # noqa: BLE001 - preemption is best effort
            log.debug("preempt failed", exc_info=True)

    def stats(self) -> dict:
        now = time.monotonic()
        queued: dict[str, int] = {}
        for job in self.waiting:
            if job.future is None or not job.future.done():
                name = PRIORITY_NAMES.get(job.priority, str(job.priority))
                queued[name] = queued.get(name, 0) + 1
        return {"slots": self.slots, "busy": len(self.running), "queued": queued,
                "running": [{"kind": PRIORITY_NAMES.get(j.priority, str(j.priority)), "label": j.label,
                             "seconds": round(now - (j.started or now), 1)}
                            for j in sorted(self.running, key=lambda j: j.seq)],
                "completed": self.completed, "preemptions": self.preemptions}


class EnginePool:
    """Warm engine processes, reused between searches."""

    def __init__(self, max_idle_per_engine: int = 2, idle_seconds: float = 180.0):
        self.max_idle = max_idle_per_engine
        self.idle_seconds = idle_seconds
        self.idle: dict[tuple, list[tuple[UciEngine, float]]] = {}
        self.busy: set[UciEngine] = set()
        self.started = 0

    async def acquire(self, spec: EngineSpec, options: dict | None = None) -> UciEngine:
        engine = None
        stack = self.idle.get(spec.key)
        while stack:
            candidate, _ = stack.pop()
            if candidate.running:
                engine = candidate
                break
        if engine is None:
            engine = await UciEngine.start(spec.command, spec.options)
            self.started += 1
        try:
            await self._apply(engine, options or {})
        except BaseException:
            await engine.kill()
            raise
        self.busy.add(engine)
        return engine

    @staticmethod
    async def _apply(engine: UciEngine, wanted: dict) -> None:
        """Set per-job options, resetting the ones a previous job changed to their defaults."""
        current = engine.job_options
        changes = {}
        for name in list(current):
            if name not in wanted:
                default = engine.options.get(name, {}).get("default")
                if default is not None and current[name] != default:
                    changes[name] = default
                del current[name]
        for name, value in wanted.items():
            if name in engine.options and current.get(name) != uci_value(value):
                changes[name] = value
                current[name] = uci_value(value)
        if changes:
            await engine.configure(changes)

    async def release(self, spec: EngineSpec, engine: UciEngine, healthy: bool = True) -> None:
        self.busy.discard(engine)
        stack = self.idle.setdefault(spec.key, [])
        if healthy and engine.running and len(stack) < self.max_idle:
            stack.append((engine, time.monotonic()))
        elif healthy:
            await engine.quit()
        else:
            await engine.kill()

    async def reap(self) -> int:
        """Close processes idle for longer than idle_seconds. Returns how many were closed."""
        now = time.monotonic()
        closed = 0
        for key, stack in list(self.idle.items()):
            keep = []
            for engine, since in stack:
                if now - since > self.idle_seconds or not engine.running:
                    await engine.quit()
                    closed += 1
                else:
                    keep.append((engine, since))
            if keep:
                self.idle[key] = keep
            else:
                del self.idle[key]
        return closed

    def process_count(self) -> int:
        return len(self.busy) + sum(len(s) for s in self.idle.values())

    async def close(self) -> None:
        stacks = list(self.idle.values())
        self.idle.clear()
        for stack in stacks:
            for engine, _ in stack:
                await engine.quit()
        for engine in list(self.busy):
            await engine.kill()
        self.busy.clear()


class EngineService:
    """Scheduler + pool: the one way the server runs engine searches."""

    def __init__(self, workers: int | None = None, max_idle_per_engine: int | None = None, idle_seconds: float = 180.0):
        self.scheduler = Scheduler(workers or default_workers())
        # Keep as many warm processes per engine as there are slots: a parallel review uses them all.
        self.pool = EnginePool(max_idle_per_engine or max(2, self.scheduler.slots), idle_seconds)

    @property
    def workers(self) -> int:
        return self.scheduler.slots

    @asynccontextmanager
    async def engine(self, spec: EngineSpec, priority: int, label: str = "", options: dict | None = None,
                     interruptible: bool = False):
        """Run a search on a warm engine once a CPU slot is free:

            async with service.engine(spec, MOVE, "bot move", {"Skill Level": 3}) as engine:
                result = await engine.go(fen, moves, movetime=500)
        """
        async with self.scheduler.slot(priority, label or spec.name) as job:
            engine = await self.pool.acquire(spec, options)
            if interruptible:
                job.preempt = engine.stop
            try:
                yield engine
            finally:
                job.preempt = None
                healthy = engine.running and not engine.searching and not engine.broken
                await self.pool.release(spec, engine, healthy)

    async def reap(self) -> int:
        return await self.pool.reap()

    def stats(self) -> dict:
        data = self.scheduler.stats()
        data["processes"] = self.pool.process_count()
        data["started"] = self.pool.started
        return data

    async def close(self) -> None:
        await self.pool.close()
