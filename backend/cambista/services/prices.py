import asyncio
import logging
from typing import TYPE_CHECKING

from cambista.db.prices import save_prices

if TYPE_CHECKING:
    from cambista.db.database import Database
    from cambista.prices.base import PriceSource

logger = logging.getLogger(__name__)


class Prices:
    def __init__(self, database: Database, source: PriceSource, timeout_seconds: float) -> None:
        self._database = database
        self._source = source
        self._timeout_seconds = timeout_seconds

    async def refresh(self) -> None:
        try:
            async with asyncio.timeout(self._timeout_seconds):
                prices_usd = await self._source.usd_prices()
        except Exception:
            logger.exception("The prices were not refreshed, so the last ones are kept")

            return

        async with self._database.connection() as connection, connection.transaction():
            await save_prices(connection, prices_usd)
