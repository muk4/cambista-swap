import asyncio
import contextlib
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from cambista.workers.passes import repeat_forever
from cambista.workers.supervisor import keep_running

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from cambista.services.loop_watch import LoopWatch


@dataclass(frozen=True)
class Loop:
    name: str
    work: Callable[[], Awaitable[None]]
    interval_seconds: float
    start_delay_seconds: float = 0
    stop_grace_seconds: float = 0
    wait_until_allowed: Callable[[], Awaitable[None]] | None = None
    network: str = ""


class Loops:
    def __init__(
        self, loops: Sequence[Loop], wait_until_ready: Callable[[], Awaitable[None]], restart_delay_seconds: float, watch: LoopWatch
    ) -> None:
        self._watch = watch
        self._loops = loops
        self._wait_until_ready = wait_until_ready
        self._restart_delay_seconds = restart_delay_seconds
        self._passes = {loop.name: asyncio.Lock() for loop in loops}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def start(self) -> None:
        now = asyncio.get_running_loop().time()

        for loop in self._loops:
            run = partial(self._run, loop, now + loop.start_delay_seconds)
            stopped = partial(self._watch.stopped, loop.network)
            self._tasks[loop.name] = asyncio.create_task(keep_running(loop.name, run, self._restart_delay_seconds, stopped))

    async def stop(self, wait_seconds: float) -> None:
        await asyncio.gather(*(self._stop(loop, wait_seconds) for loop in self._loops if loop.name in self._tasks))

    async def _stop(self, loop: Loop, wait_seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(loop.stop_grace_seconds):
                await self._passes[loop.name].acquire()

        task = self._tasks[loop.name]
        task.cancel()
        await asyncio.wait({task}, timeout=wait_seconds)

    async def _run(self, loop: Loop, start_at: float) -> None:
        await self._wait_until_ready()

        if loop.wait_until_allowed is not None:
            await loop.wait_until_allowed()

        delay_seconds = max(0, start_at - asyncio.get_running_loop().time())
        self._watch.expect(loop.name, loop.network, delay_seconds, loop.interval_seconds)
        await asyncio.sleep(delay_seconds)
        await repeat_forever(loop.name, partial(self._pass, loop), loop.interval_seconds)

    async def _pass(self, loop: Loop) -> None:
        async with self._passes[loop.name]:
            try:
                await loop.work()
            except Exception as error:
                await self._watch.failed(loop.name, error)
                raise

            self._watch.succeeded(loop.name)
