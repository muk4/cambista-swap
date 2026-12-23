import asyncio
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from cambista.workers.passes import repeat_forever
from cambista.workers.supervisor import keep_running

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence


@dataclass(frozen=True)
class Loop:
    name: str
    work: Callable[[], Awaitable[None]]
    interval_seconds: float
    start_delay_seconds: float = 0


class Loops:
    def __init__(self, loops: Sequence[Loop], wait_until_ready: Callable[[], Awaitable[None]], restart_delay_seconds: float) -> None:
        self._loops = loops
        self._wait_until_ready = wait_until_ready
        self._restart_delay_seconds = restart_delay_seconds
        self._tasks: set[asyncio.Task[None]] = set()

    def start(self) -> None:
        now = asyncio.get_running_loop().time()

        for loop in self._loops:
            run = partial(self._run, loop, now + loop.start_delay_seconds)
            self._tasks.add(asyncio.create_task(keep_running(loop.name, run, self._restart_delay_seconds)))

    async def stop(self, wait_seconds: float) -> None:
        for task in self._tasks:
            task.cancel()

        if self._tasks:
            await asyncio.wait(self._tasks, timeout=wait_seconds)

    async def _run(self, loop: Loop, start_at: float) -> None:
        await self._wait_until_ready()
        await asyncio.sleep(max(0, start_at - asyncio.get_running_loop().time()))
        await repeat_forever(loop.name, loop.work, loop.interval_seconds)
