import asyncio
import logging
from typing import TYPE_CHECKING

from cambista.db.database import DATABASE_ERRORS, Database

if TYPE_CHECKING:
    from cambista.services.migrations import Migrations

logger = logging.getLogger(__name__)


class Health:
    def __init__(self, database: Database, migrations: Migrations, timeout_seconds: float) -> None:
        self._database = database
        self._migrations = migrations
        self._timeout_seconds = timeout_seconds
        self._probes: set[asyncio.Task[None]] = set()

    async def is_database_up(self) -> bool:
        if not self._migrations.is_done:
            return False

        probe = asyncio.create_task(self._database.ping())
        self._probes.add(probe)
        probe.add_done_callback(self._forget)
        answered, _ = await asyncio.wait({probe}, timeout=self._timeout_seconds)

        if not answered:
            probe.cancel()
            logger.warning("The database did not answer in %s seconds", self._timeout_seconds)

            return False

        try:
            probe.result()
        except DATABASE_ERRORS as error:
            logger.warning("The database is down: %r", error)

            return False

        return True

    def _forget(self, probe: asyncio.Task[None]) -> None:
        self._probes.discard(probe)

        if not probe.cancelled():
            probe.exception()
