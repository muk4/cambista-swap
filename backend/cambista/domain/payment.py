from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID


class PaymentKind(StrEnum):
    PAYOUT = "payout"
    REFUND = "refund"


class PaymentStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    RETRY_WAIT = "retry_wait"
    CONFIRMED = "confirmed"
    FAILED = "failed"


@dataclass(frozen=True)
class Payment:
    id: int
    kind: PaymentKind
    swap_id: UUID
    from_index: int | None
    to_address: str
    amount: Decimal
    attempts: int
