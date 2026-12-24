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
    SWEEP = "sweep"
    FAUCET = "faucet"


class PaymentStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    RETRY_WAIT = "retry_wait"
    CONFIRMED = "confirmed"
    FAILED = "failed"


PAYING_STATUS = {PaymentKind.PAYOUT: SwapStatus.PAYING_OUT, PaymentKind.REFUND: SwapStatus.REFUNDING, PaymentKind.SWEEP: SwapStatus.COMPLETED}


@dataclass(frozen=True)
class Payment:
    id: int
    kind: PaymentKind
    swap_id: UUID | None
    from_index: int | None
    to_address: str
    amount: Decimal
    attempts: int
    is_main: bool

    @property
    def is_collection(self) -> bool:
        return self.kind is PaymentKind.SWEEP

    def is_due(self, status: SwapStatus | None) -> bool:
        if self.kind is PaymentKind.FAUCET:
            return True

        return status is PAYING_STATUS[self.kind] if self.is_main or self.is_collection else status in FURTHER_REFUND_STATUSES
