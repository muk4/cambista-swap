from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from enum import StrEnum

from cambista.domain.amounts import EXACT, round_down

DIVISION_RESIDUE_REMOVED = Context(prec=60, rounding=ROUND_HALF_EVEN)


class RateType(StrEnum):
    FLOATING = "floating"
    FIXED = "fixed"


def exact_rate(deposit_price: Decimal, payout_price: Decimal) -> Decimal:
    with localcontext(EXACT):
        return deposit_price / payout_price


def after_network_fee(amount: Decimal, fee: Decimal) -> Decimal:
    with localcontext(EXACT):
        return amount - fee


def payout_at_rate(deposit: Decimal, rate: Decimal, fee: Decimal, decimals: int) -> Decimal:
    with localcontext(EXACT):
        amount = deposit * rate * (1 - fee)

    return round_down(DIVISION_RESIDUE_REMOVED.plus(amount), decimals)


def deposit_for(payout: Decimal, rate: Decimal, fee: Decimal) -> Decimal:
    with localcontext(EXACT):
        return payout / (rate * (1 - fee))


def payout_amount(deposit: Decimal, deposit_price: Decimal, payout_price: Decimal, fee: Decimal, decimals: int) -> Decimal:
    return payout_at_rate(deposit, exact_rate(deposit_price, payout_price), fee, decimals)
