from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Context, Decimal, localcontext

from cambista.domain.amounts import to_significant_digits


@dataclass(frozen=True)
class Limits:
    minimum: Decimal
    maximum: Decimal

    def allows(self, amount: Decimal) -> bool:
        return self.minimum <= amount <= self.maximum


def _in_asset(usd: Decimal, price_usd: Decimal, digits: int, decimals: int, rounding: str) -> Decimal:
    with localcontext(Context(prec=80, rounding=rounding)):
        amount = usd / price_usd

    return to_significant_digits(amount, digits, decimals, rounding)


def swap_limits(price_usd: Decimal, minimum_usd: Decimal, maximum_usd: Decimal, *, decimals: int, digits: int) -> Limits:
    return Limits(
        minimum=_in_asset(minimum_usd, price_usd, digits, decimals, ROUND_CEILING),
        maximum=_in_asset(maximum_usd, price_usd, digits, decimals, ROUND_FLOOR),
    )
