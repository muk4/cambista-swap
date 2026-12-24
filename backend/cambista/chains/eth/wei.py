from typing import TYPE_CHECKING

from cambista.domain.amounts import from_smallest_units, to_smallest_units

if TYPE_CHECKING:
    from decimal import Decimal

WEI_DECIMALS = 18


def to_wei(amount: Decimal) -> int:
    return to_smallest_units(amount, WEI_DECIMALS)


def from_wei(wei: int) -> Decimal:
    return from_smallest_units(wei, WEI_DECIMALS)
