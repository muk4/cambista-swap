from dataclasses import dataclass
from decimal import ROUND_DOWN, Context, Decimal, localcontext

EXACT = Context(prec=80, rounding=ROUND_DOWN)


@dataclass(frozen=True)
class AmountFormat:
    whole_digits: int
    fraction_digits: int


def step(decimals: int) -> Decimal:
    return Decimal(1).scaleb(-decimals)


def round_down(amount: Decimal, decimals: int) -> Decimal:
    with localcontext(EXACT):
        return amount.quantize(step(decimals), rounding=ROUND_DOWN)


def to_significant_digits(amount: Decimal, digits: int, decimals: int, rounding: str) -> Decimal:
    places = min(digits - 1 - amount.adjusted(), decimals)

    with localcontext(EXACT):
        return amount.quantize(step(places), rounding=rounding)


def plain(amount: Decimal) -> str:
    text = format(amount, "f")

    return text.rstrip("0").rstrip(".") if "." in text else text


def plain_or_none(amount: Decimal | None) -> str | None:
    return None if amount is None else plain(amount)


def to_smallest_units(amount: Decimal, decimals: int) -> int:
    with localcontext(EXACT):
        units = amount.scaleb(decimals)

    if units != units.to_integral_value():
        message = f"{amount} has more than {decimals} decimal places"
        raise ValueError(message)

    return int(units)


def from_smallest_units(units: int, decimals: int) -> Decimal:
    with localcontext(EXACT):
        return Decimal(units).scaleb(-decimals)
