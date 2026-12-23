import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cambista.services.prices import Prices

logger = logging.getLogger(__name__)


async def refresh_prices_forever(prices: Prices, interval_seconds: float) -> None:
    while True:
        try:
            await prices.refresh()
        except Exception:
            logger.exception("The prices were not refreshed, so the last ones stay")

        await asyncio.sleep(interval_seconds)
