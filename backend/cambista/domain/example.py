from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING

from cambista.domain.amounts import EXACT
from cambista.domain.limits import swap_limits

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cambista.domain.offer import Offer


@dataclass(frozen=True)
class ExampleLimits:
    deposit_asset: str
    payout_asset: str
    usd: Decimal
    daily: int


@dataclass(frozen=True)
class OpenDeposits:
    amount: Decimal
    count: int


def example_amount(offer: Offer, limits: ExampleLimits, prices_usd: Mapping[str, Decimal]) -> Decimal:
    asset = offer.asset(limits.deposit_asset)
    price = prices_usd[asset.code]

    return swap_limits(price, limits.usd, offer.maximum_usd, decimals=asset.decimals, digits=offer.limit_digits).minimum


def covers(balance: Decimal, waiting: OpenDeposits, amount: Decimal, fee: Decimal) -> bool:
    with localcontext(EXACT):
        return balance - waiting.amount - waiting.count * fee >= amount + fee
