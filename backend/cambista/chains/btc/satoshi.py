from typing import TYPE_CHECKING

from cambista.domain.amounts import from_smallest_units, to_smallest_units

if TYPE_CHECKING:
    from decimal import Decimal

SATOSHI_DECIMALS = 8


def to_satoshi(amount: Decimal) -> int:
    return to_smallest_units(amount, SATOSHI_DECIMALS)


def from_satoshi(satoshi: int) -> Decimal:
    return from_smallest_units(satoshi, SATOSHI_DECIMALS)
