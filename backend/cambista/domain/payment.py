from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID


class PaymentKind(StrEnum):
    PAYOUT = "payout"


class PaymentStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    CONFIRMED = "confirmed"


@dataclass(frozen=True)
class Payment:
    id: int
    swap_id: UUID
    to_address: str
    amount: Decimal
