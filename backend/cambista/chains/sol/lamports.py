from typing import TYPE_CHECKING

from cambista.domain.amounts import from_smallest_units, to_smallest_units

if TYPE_CHECKING:
    from decimal import Decimal

LAMPORT_DECIMALS = 9


def to_lamports(amount: Decimal) -> int:
    return to_smallest_units(amount, LAMPORT_DECIMALS)


def from_lamports(lamports: int) -> Decimal:
    return from_smallest_units(lamports, LAMPORT_DECIMALS)
