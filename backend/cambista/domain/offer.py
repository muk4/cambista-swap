from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal

    from cambista.domain.amounts import AmountFormat
    from cambista.domain.assets import Asset
    from cambista.domain.fees import RateType


@dataclass(frozen=True)
class Offer:
    assets: tuple[Asset, ...]
    fees: Mapping[RateType, Decimal]
    minimum_usd: Decimal
    maximum_usd: Decimal
    start_usd: Decimal
    start_digits: int
    limit_digits: int
    amount_format: AmountFormat
    deposit_tolerance: Decimal
    wallet_share: Decimal
    daily_payout_usd: Decimal
    active_swaps: int
    switched_off: tuple[str, ...] = ()

    @property
    def offered(self) -> tuple[Asset, ...]:
        return tuple(asset for asset in self.assets if asset.code not in self.switched_off)

    def asset(self, code: str) -> Asset:
        return next(asset for asset in self.assets if asset.code == code)

    def find(self, code: str) -> Asset | None:
        return next((asset for asset in self.offered if asset.code == code), None)
