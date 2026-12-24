from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from cambista.domain.swap import FURTHER_REFUND_STATUSES, SwapStatus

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


PAYING_STATUS = {PaymentKind.PAYOUT: SwapStatus.PAYING_OUT, PaymentKind.REFUND: SwapStatus.REFUNDING}


@dataclass(frozen=True)
class Payment:
    id: int
    kind: PaymentKind
    swap_id: UUID
    from_index: int | None
    to_address: str
    amount: Decimal
    attempts: int
    is_main: bool

    def is_due(self, status: SwapStatus) -> bool:
        return status is PAYING_STATUS[self.kind] if self.is_main else status in FURTHER_REFUND_STATUSES
