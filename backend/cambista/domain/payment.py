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
    EXAMPLE_DEPOSIT = "example_deposit"


class PaymentStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    RETRY_WAIT = "retry_wait"
    CONFIRMED = "confirmed"
    FAILED = "failed"


UNSENT_STATUSES = (PaymentStatus.QUEUED, PaymentStatus.RETRY_WAIT)
PAYING_STATUS = {
    PaymentKind.PAYOUT: SwapStatus.PAYING_OUT,
    PaymentKind.REFUND: SwapStatus.REFUNDING,
    PaymentKind.SWEEP: SwapStatus.COMPLETED,
    PaymentKind.EXAMPLE_DEPOSIT: SwapStatus.WAITING_DEPOSIT,
}
ONE_OF_A_SWAP = frozenset({PaymentKind.SWEEP, PaymentKind.EXAMPLE_DEPOSIT})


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
    deposit_hash: str | None = None

    @property
    def is_collection(self) -> bool:
        return self.kind is PaymentKind.SWEEP

    @property
    def settles_its_swap(self) -> bool:
        return self.kind in {PaymentKind.PAYOUT, PaymentKind.REFUND}

    def is_due(self, status: SwapStatus | None) -> bool:
        if self.kind is PaymentKind.FAUCET:
            return True

        return status is PAYING_STATUS[self.kind] if self.is_main or self.kind in ONE_OF_A_SWAP else status in FURTHER_REFUND_STATUSES
