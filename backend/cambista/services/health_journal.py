import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.database import DATABASE_ERRORS
from cambista.db.health_events import save_health_event
from cambista.domain.health import Problem

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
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
        await self.note_all([Problem(code, network)])

    async def note_all(self, problems: Iterable[Problem]) -> None:
        now = self._clock()
        unsaved: list[Problem] = []

        for told in problems:
            problem = Problem(told.code, told.network if self._config.offer.find(told.network) else "")
            self._seen[problem] = now
            saved = self._saved.get(problem)

            if saved is None or now - saved >= timedelta(seconds=self._config.health_event_resolution_seconds):
                self._saved[problem] = now
                unsaved.append(problem)

        if unsaved:
            await self._save(unsaved, now)

    def remembered(self, since: datetime) -> set[Problem]:
        return {problem for problem, seen in self._seen.items() if seen >= since}

    async def _save(self, problems: list[Problem], at: datetime) -> None:
        try:
            async with asyncio.timeout(self._config.health_save_seconds), self._database.connection() as connection:
                for problem in problems:
                    await save_health_event(connection, problem, at)
        except DATABASE_ERRORS as error:
            logger.warning("The health events %s were not all saved, so only this copy knows them: %r", ", ".join(map(str, problems)), error)
