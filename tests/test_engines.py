import asyncio
import unittest

from chesslab.core.board import STARTING_FEN
from chesslab.server.engines import ASSIST, EVAL, MOVE, REVIEW, EngineService, EngineSpec, Scheduler


class SchedulerTest(unittest.IsolatedAsyncioTestCase):
    async def test_priority_order(self):
        sched = Scheduler(1)
        order = []
        gate = asyncio.Event()

        async def job(priority, name, hold=None):
            async with sched.slot(priority, name):
                order.append(name)
                if hold is not None:
                    await hold.wait()

        first = asyncio.create_task(job(REVIEW, "first", gate))
        await asyncio.sleep(0)
        waiters = [asyncio.create_task(job(p, n)) for p, n in
                   ((REVIEW, "review"), (EVAL, "eval"), (MOVE, "move"), (ASSIST, "assist"))]
        await asyncio.sleep(0)
        self.assertEqual(sched.stats()["queued"], {"review": 1, "eval": 1, "move": 1, "assist": 1})
        gate.set()
        await asyncio.gather(first, *waiters)
        self.assertEqual(order, ["first", "move", "assist", "eval", "review"])
        self.assertEqual(sched.stats()["busy"], 0)

    async def test_slots_run_in_parallel(self):
        sched = Scheduler(2)
        running, peak = 0, 0

        async def job():
            nonlocal running, peak
            async with sched.slot(REVIEW):
                running += 1
                peak = max(peak, running)
                await asyncio.sleep(0.01)
                running -= 1

        await asyncio.gather(*(job() for _ in range(6)))
        self.assertEqual(peak, 2)

    async def test_preempts_interruptible_work(self):
        sched = Scheduler(1)
        stopped = asyncio.Event()

        async def long_eval():
            async with sched.slot(EVAL, "board") as job:
                job.preempt = stopped.set
                await stopped.wait()       # "search" until asked to stop

        task = asyncio.create_task(long_eval())
        await asyncio.sleep(0)
        async with sched.slot(MOVE, "bot"):
            self.assertTrue(stopped.is_set())
        await task
        self.assertEqual(sched.preemptions, 1)

    async def test_cancelled_waiter_leaves_queue(self):
        sched = Scheduler(1)
        gate = asyncio.Event()

        async def hold():
            async with sched.slot(MOVE):
                await gate.wait()

        holder = asyncio.create_task(hold())
        await asyncio.sleep(0)

        async def wait_slot():
            async with sched.slot(REVIEW):
                pass

        waiter = asyncio.create_task(wait_slot())
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        gate.set()
        await holder
        self.assertEqual(sched.stats()["queued"], {})
        async with sched.slot(REVIEW):      # the slot is free again
            pass


class EngineServiceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.service = EngineService(workers=1)
        self.spec = EngineSpec.of("ChessLab", "builtin")

    async def asyncTearDown(self):
        await self.service.close()

    async def test_reuses_processes_and_resets_options(self):
        async with self.service.engine(self.spec, MOVE, "a", {"Level": 0}) as engine:
            first = engine
            result = await engine.go(STARTING_FEN, (), movetime=50)
            self.assertIsNotNone(result.bestmove)
            self.assertEqual(engine.job_options, {"Level": "0"})
        async with self.service.engine(self.spec, MOVE, "b") as engine:
            self.assertIs(engine, first)               # warm process reused
            self.assertEqual(engine.job_options, {})   # Level back to its default
        self.assertEqual(self.service.stats()["processes"], 1)
        self.assertEqual(self.service.pool.started, 1)

    async def test_cancelled_search_keeps_engine_usable(self):
        async def search():
            async with self.service.engine(self.spec, EVAL, "board", interruptible=True) as engine:
                await engine.go(STARTING_FEN, (), movetime=5000)

        task = asyncio.create_task(search())
        await asyncio.sleep(0.5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        async with self.service.engine(self.spec, MOVE, "after") as engine:
            result = await engine.go(STARTING_FEN, ["e2e4"], movetime=50)
            self.assertIsNotNone(result.bestmove)
        self.assertEqual(self.service.pool.started, 1)

    async def test_urgent_move_interrupts_analysis_board(self):
        async def board_eval():
            async with self.service.engine(self.spec, EVAL, "board", interruptible=True) as engine:
                return await engine.go(STARTING_FEN, (), movetime=8000)

        loop = asyncio.get_running_loop()
        started = loop.time()
        task = asyncio.create_task(board_eval())
        await asyncio.sleep(0.5)
        async with self.service.engine(self.spec, MOVE, "bot") as engine:
            await engine.go(STARTING_FEN, (), movetime=50)
        self.assertLess(loop.time() - started, 5)
        result = await task
        self.assertIsNotNone(result.bestmove)    # the interrupted search still answered

    async def test_reap_closes_idle_processes(self):
        self.service.pool.idle_seconds = 0
        async with self.service.engine(self.spec, MOVE):
            pass
        self.assertEqual(await self.service.reap(), 1)
        self.assertEqual(self.service.stats()["processes"], 0)


if __name__ == "__main__":
    unittest.main()
