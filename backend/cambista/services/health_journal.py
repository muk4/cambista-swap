import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.database import DATABASE_ERRORS
from cambista.db.health_events import save_health_event
from cambista.domain.health import Problem

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from cambista.config import Config
    from cambista.db.database import Database

logger = logging.getLogger(__name__)


class HealthJournal:
    def __init__(self, database: Database, config: Config, clock: Callable[[], datetime]) -> None:
        self._database = database
        self._config = config
        self._clock = clock
        self._seen: dict[Problem, datetime] = {}
        self._saved: dict[Problem, datetime] = {}

    async def note(self, code: str, network: str = "") -> None:
        problem = Problem(code, network if self._config.offer.find(network) else "")
        now = self._clock()
        self._seen[problem] = now
        saved = self._saved.get(problem)

        if saved is None or now - saved >= timedelta(seconds=self._config.health_event_resolution_seconds):
            self._saved[problem] = now
            await self._save(problem, now)

    def remembered(self, since: datetime) -> set[Problem]:
        return {problem for problem, seen in self._seen.items() if seen >= since}

    async def _save(self, problem: Problem, at: datetime) -> None:
        try:
            async with asyncio.timeout(self._config.health_timeout_seconds), self._database.connection() as connection:
                await save_health_event(connection, problem, at)
        except DATABASE_ERRORS as error:
            logger.warning("The health event %s was not saved, so only this copy knows it: %r", problem, error)
