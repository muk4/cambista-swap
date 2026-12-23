import asyncio
import contextlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from interfering_network import Interference

IS_ANOTHER_SESSION_WAITING_FOR_THIS_ONE = """
    SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
"""


def meeting(copies: int) -> Interference:
    barrier = asyncio.Barrier(copies)

    async def meet() -> None:
        with contextlib.suppress(TimeoutError, asyncio.BrokenBarrierError):
            async with asyncio.timeout(1):
                await barrier.wait()

    return meet
