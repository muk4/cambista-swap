from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime


class EventType(StrEnum):
    SWAP_CREATED = "swap_created"
    WAITING_FOR_DEPOSIT = "waiting_for_deposit"
    DEPOSIT_DETECTED = "deposit_detected"
    CONFIRMATIONS = "confirmations"
    DEPOSIT_CONFIRMED = "deposit_confirmed"
    RATE_SET = "rate_set"
    PAYOUT_SENT = "payout_sent"
    PAYOUT_RETRYING = "payout_retrying"
    PAYOUT_CONFIRMED = "payout_confirmed"
    SWAP_COMPLETED = "swap_completed"
    AMOUNT_OUTSIDE_TOLERANCE = "amount_outside_tolerance"
    LATE_DEPOSIT = "late_deposit"
    REFUND_SENT = "refund_sent"
    REFUND_CONFIRMED = "refund_confirmed"
    SWAP_EXPIRED = "swap_expired"
    ERROR = "error"


class ConfirmedTransfer(StrEnum):
    DEPOSIT = "deposit"
    PAYOUT = "payout"
    REFUND = "refund"


@dataclass(frozen=True)
class NewEvent:
    type: EventType
    data: Mapping[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True)
class Event:
    id: int
    type: EventType
    data: Mapping[str, str]
    created_at: datetime


def confirmations_event(of: ConfirmedTransfer, count: int, required: int) -> NewEvent:
    return NewEvent(EventType.CONFIRMATIONS, {"of": of, "count": str(count), "required": str(required)})


def retry_event(of: ConfirmedTransfer, count: int, allowed: int) -> NewEvent:
    return NewEvent(EventType.PAYOUT_RETRYING, {"of": of, "count": str(count), "required": str(allowed)})


def opening_events(deposit_asset: str) -> tuple[NewEvent, ...]:
    return (NewEvent(EventType.SWAP_CREATED), NewEvent(EventType.WAITING_FOR_DEPOSIT, {"asset": deposit_asset}))
