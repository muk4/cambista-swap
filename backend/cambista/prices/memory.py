import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal


class MemoryPrices:
    def __init__(self, prices: Mapping[str, Decimal]) -> None:
        self.prices = prices
        self.failure: BaseException | None = None
        self.silent_calls = 0
        self.calls = 0

    async def usd_prices(self) -> Mapping[str, Decimal]:
        self.calls += 1

        if self.silent_calls > 0:
            self.silent_calls -= 1
            await asyncio.Event().wait()

        if self.failure is not None:
            raise self.failure

        return dict(self.prices)
