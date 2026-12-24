from dataclasses import dataclass
from decimal import Decimal, localcontext

from cambista.domain.amounts import EXACT


@dataclass(frozen=True)
class ServiceWallet:
    asset: str
    is_test: bool = False

    def __str__(self) -> str:
        return f"{self.asset} test" if self.is_test else self.asset


def usd_value(balance: Decimal, price_usd: Decimal) -> Decimal:
    with localcontext(EXACT):
        return balance * price_usd


def is_low(balance: Decimal, price_usd: Decimal, threshold_usd: Decimal) -> bool:
    return usd_value(balance, price_usd) < threshold_usd
