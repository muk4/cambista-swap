import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.chain_state import end_silence, note_silence
from cambista.db.payments import move_retries

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.db.database import Database

logger = logging.getLogger(__name__)


class Outages:
    def __init__(self, database: Database, clock: Callable[[], datetime], outage_seconds: float, retry_waits_seconds: tuple[float, ...]) -> None:
        self._database = database
        self._clock = clock
        self._shortest = timedelta(seconds=outage_seconds)
        self._longest_wait = timedelta(seconds=max(retry_waits_seconds))

    async def note_silence(self, asset: str) -> None:
        now = self._clock()

        async with self._database.connection() as connection:
            if await note_silence(connection, asset, now, now - self._shortest):
                logger.error("The %s network is down, so no swap with it is created and nothing is signed until it answers", asset)

    async def end(self, connection: PoolConnectionProxy, asset: str) -> None:
        down_since = await end_silence(connection, asset)

        if down_since is not None:
            now = self._clock()
            lasted = now - down_since
            await move_retries(connection, asset, down_since, lasted, now + self._longest_wait)
            logger.warning("The %s network is up again after %s", asset, lasted)
