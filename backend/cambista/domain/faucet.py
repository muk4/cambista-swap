from dataclasses import dataclass
from decimal import ROUND_FLOOR, Context, Decimal, localcontext

from cambista.domain.amounts import to_significant_digits


@dataclass(frozen=True)
class FaucetLimits:
    usd: Decimal
    claim_window_seconds: float
    answer_wait_seconds: float
    check_seconds: float
    forget_seconds: float


@dataclass(frozen=True)
class Claim:
    asset: str
    address: str
    ip: str


def faucet_amount(usd: Decimal, price_usd: Decimal, *, digits: int, decimals: int) -> Decimal:
    with localcontext(Context(prec=80, rounding=ROUND_FLOOR)):
        amount = usd / price_usd

    return to_significant_digits(amount, digits, decimals, ROUND_FLOOR)
