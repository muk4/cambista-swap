import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


async def repeat_forever(name: str, work: Callable[[], Awaitable[None]], interval_seconds: float) -> None:
    while True:
        try:
            await work()
        except Exception:
            logger.exception("A pass of the %s failed and will be tried again", name)

        await asyncio.sleep(interval_seconds)
