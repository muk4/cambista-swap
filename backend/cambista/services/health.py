import asyncio
import logging

from cambista.db.database import DATABASE_ERRORS, Database

logger = logging.getLogger(__name__)


class Health:
    def __init__(self, database: Database, timeout_seconds: float) -> None:
        self._database = database
        self._timeout_seconds = timeout_seconds

    async def is_database_up(self) -> bool:
        try:
            await self._database.migrate()

            async with asyncio.timeout(self._timeout_seconds):
                await self._database.ping()
        except DATABASE_ERRORS as error:
            logger.warning("The database is down: %r", error)

            return False

        return True
