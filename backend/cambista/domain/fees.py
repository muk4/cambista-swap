from decimal import Decimal, localcontext
from enum import StrEnum

from cambista.domain.amounts import EXACT, round_down


class RateType(StrEnum):
    FLOATING = "floating"
    FIXED = "fixed"


def payout_amount(deposit: Decimal, deposit_price: Decimal, payout_price: Decimal, fee: Decimal, decimals: int) -> Decimal:
    with localcontext(EXACT):
        return round_down(deposit * deposit_price * (1 - fee) / payout_price, decimals)
