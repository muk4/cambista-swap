import asyncio
import logging
from typing import TYPE_CHECKING

from cambista.db.database import TRY_AGAIN_LATER, Database

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)


class Migrations:
    def __init__(self, database: Database, retry_seconds: float, on_broken: Callable[[], None]) -> None:
        self._database = database
        self._retry_seconds = retry_seconds
        self._on_broken = on_broken
        self._task: asyncio.Task[None] | None = None
        self._first_attempt_failed = asyncio.Event()
        self._done = asyncio.Event()

    @property
    def is_done(self) -> bool:
        return self._done.is_set()

    async def wait_until_done(self) -> None:
        await self._done.wait()

    async def start(self, wait_seconds: float) -> None:
        self._task = asyncio.create_task(self._apply_until_done())
        failure = asyncio.create_task(self._first_attempt_failed.wait())
        await asyncio.wait({self._task, failure}, timeout=wait_seconds, return_when=asyncio.FIRST_COMPLETED)
        failure.cancel()

        if self._task.done():
            self._task.result()
        else:
            self._task.add_done_callback(self._report_broken)

    async def stop(self, wait_seconds: float) -> None:
        if self._task is None or self._task.done():
            return

        self._task.cancel()
        await asyncio.wait({self._task}, timeout=wait_seconds)

    async def _apply_until_done(self) -> None:
        while True:
            try:
                await self._database.migrate()
            except TRY_AGAIN_LATER as error:
                task = asyncio.current_task()

                if task is not None and task.cancelling():
                    raise asyncio.CancelledError from error

                logger.warning("The migrations will be tried again: %r", error)
                self._first_attempt_failed.set()
                await asyncio.sleep(self._retry_seconds)
            else:
                self._done.set()

                return

    def _report_broken(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.critical("A migration failed, so the server stops", exc_info=error)
            self._on_broken()
