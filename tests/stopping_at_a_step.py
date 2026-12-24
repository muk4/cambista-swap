import asyncio
import contextlib
from functools import partial
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Coroutine, Generator


class StoppedAtStep:
    def __init__(self, work: Coroutine[object, None, None], step: int) -> None:
        self._work = work
        self._steps_left = step
        self.is_stopped = False

    def __await__(self) -> Generator[object]:
        proceed = partial(self._work.send, None)

        while True:
            try:
                waiting_for = proceed()
            except StopIteration:
                return

            self._steps_left -= 1

            if self._steps_left == 0:
                self.is_stopped = True
                stop_this_task()

            try:
                yield waiting_for
            except asyncio.CancelledError as stop:
                proceed = partial(self._work.throw, stop)
            else:
                proceed = partial(self._work.send, None)


async def is_stopped_at(work: Coroutine[object, None, None], step: int) -> bool:
    stopped = StoppedAtStep(work, step)

    async def run() -> None:
        await stopped

    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.create_task(run())

    return stopped.is_stopped


def stop_this_task() -> None:
    task = asyncio.current_task()

    if task is not None:
        task.cancel()
