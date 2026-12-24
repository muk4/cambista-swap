import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

logger = logging.getLogger(__name__)


async def keep_running(
    name: str,
    work: Callable[[], Coroutine[None, None, None]],
    restart_delay_seconds: float,
    on_stop: Callable[[], Awaitable[None]] | None = None,
) -> None:
    while True:
        task = asyncio.create_task(work(), name=name)

        try:
            await asyncio.wait({task})
        finally:
            if not task.done():
                task.cancel()
                await asyncio.wait({task})

        error = None if task.cancelled() else task.exception()
        logger.error("The %s stopped and will start again", name, exc_info=error)

        if on_stop is not None:
            await on_stop()

        await asyncio.sleep(restart_delay_seconds)
