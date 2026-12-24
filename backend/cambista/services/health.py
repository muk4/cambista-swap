import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.db.database import DATABASE_ERRORS, Database
from cambista.db.payments import read_stuck_networks

if TYPE_CHECKING:
    from cambista.services.migrations import Migrations

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HealthReport:
    is_database_up: bool
    stuck_networks: tuple[str, ...] = ()


DOWN = HealthReport(is_database_up=False)


class Health:
    def __init__(self, database: Database, migrations: Migrations, timeout_seconds: float) -> None:
        self._database = database
        self._migrations = migrations
        self._timeout_seconds = timeout_seconds
        self._probes: set[asyncio.Task[HealthReport]] = set()

    async def report(self) -> HealthReport:
        if not self._migrations.is_done:
            return DOWN

        probe = asyncio.create_task(self._look())
        self._probes.add(probe)
        probe.add_done_callback(self._forget)
        answered, _ = await asyncio.wait({probe}, timeout=self._timeout_seconds)

        if not answered:
            probe.cancel()
            logger.warning("The database did not answer in %s seconds", self._timeout_seconds)

            return DOWN

        try:
            return probe.result()
        except DATABASE_ERRORS as error:
            logger.warning("The database is down: %r", error)

            return DOWN

    async def _look(self) -> HealthReport:
        await self._database.ping()

        async with self._database.connection() as connection:
            return HealthReport(is_database_up=True, stuck_networks=tuple(await read_stuck_networks(connection)))

    def _forget(self, probe: asyncio.Task[HealthReport]) -> None:
        self._probes.discard(probe)

        if not probe.cancelled():
            probe.exception()
