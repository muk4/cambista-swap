from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal


class PriceSource(Protocol):
    async def usd_prices(self) -> Mapping[str, Decimal]: ...
