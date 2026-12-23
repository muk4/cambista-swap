from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol


class PriceSource(Protocol):
    async def usd_prices(self) -> Mapping[str, Decimal]: ...
