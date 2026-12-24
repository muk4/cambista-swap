from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from cambista.domain.fees import payout_amount

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from decimal import Decimal
    from uuid import UUID

    from cambista.domain.fees import RateType
    from cambista.domain.offer import Offer
    from cambista.domain.quote import QuoteRequest


class SwapStatus(StrEnum):
    WAITING_DEPOSIT = "waiting_deposit"
    CONFIRMING = "confirming"
    PAYING_OUT = "paying_out"
    COMPLETED = "completed"
    EXPIRED = "expired"
    REFUNDING = "refunding"
    REFUNDED = "refunded"
    FAILED = "failed"


FINAL_STATUSES = frozenset({SwapStatus.COMPLETED, SwapStatus.EXPIRED, SwapStatus.REFUNDED, SwapStatus.FAILED})
ACTIVE_STATUSES = tuple(status for status in SwapStatus if status not in FINAL_STATUSES)


class SwapReason(StrEnum):
    WRONG_AMOUNT = "wrong_amount"
    LATE_DEPOSIT = "late_deposit"
    BELOW_FEE = "below_fee"
    NO_CONFIRMATIONS = "no_confirmations"
    PAYMENT_FAILED = "payment_failed"


UNSETTLED_STATUSES = (SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING, SwapStatus.REFUNDING)
FURTHER_REFUND_STATUSES = (SwapStatus.CONFIRMING, SwapStatus.PAYING_OUT, SwapStatus.COMPLETED, SwapStatus.REFUNDED)


@dataclass(frozen=True)
class SwapRequest:
    quote: QuoteRequest
    payout_address: str
    refund_address: str
    is_example: bool = False


@dataclass(frozen=True)
class Swap:
    id: UUID
    deposit_asset: str
    payout_asset: str
    rate_type: RateType
    status: SwapStatus
    deposit_amount: Decimal
    payout_amount: Decimal | None
    rate: Decimal | None
    fee: Decimal | None
    payout_address: str
    refund_address: str
    deposit_index: int
    deposit_address: str
    expires_at: datetime
    reason: SwapReason | None = None
    watch_until: datetime | None = None
    is_deposit_limit_reached: bool = False
    is_example: bool = False

    @property
    def leaves_further_deposits(self) -> bool:
        return self.is_deposit_limit_reached or self.status is SwapStatus.FAILED

    def seconds_left(self, now: datetime) -> int:
        return max(0, int((self.expires_at - now).total_seconds()))

    def refund_until(self, now: datetime) -> datetime | None:
        if self.status is not SwapStatus.EXPIRED or self.watch_until is None or now > self.watch_until:
            return None

        return self.watch_until


def agreed_fee(offer: Offer, swap: Swap) -> Decimal:
    return offer.fees[swap.rate_type] if swap.fee is None else swap.fee


def estimated_payout(offer: Offer, prices_usd: Mapping[str, Decimal], swap: Swap) -> Decimal:
    return payout_amount(
        swap.deposit_amount,
        prices_usd[swap.deposit_asset],
        prices_usd[swap.payout_asset],
        agreed_fee(offer, swap),
        offer.asset(swap.payout_asset).decimals,
    )
