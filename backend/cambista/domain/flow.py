from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from cambista.domain.amounts import plain
from cambista.domain.events import ConfirmedTransfer, EventType, NewEvent, confirmations_event
from cambista.domain.fees import exact_rate, payout_at_rate
from cambista.domain.swap import Swap, SwapStatus, agreed_fee

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal

    from cambista.domain.offer import Offer

NEXT_STATUSES = {
    SwapStatus.WAITING_DEPOSIT: {SwapStatus.CONFIRMING},
    SwapStatus.CONFIRMING: {SwapStatus.PAYING_OUT},
    SwapStatus.PAYING_OUT: {SwapStatus.COMPLETED},
}


class ForbiddenTransitionError(Exception):
    def __init__(self, current: SwapStatus, wanted: SwapStatus) -> None:
        super().__init__(f"A swap cannot go from {current} to {wanted}")


@dataclass(frozen=True)
class Step:
    swap: Swap
    events: tuple[NewEvent, ...]


def move(swap: Swap, status: SwapStatus) -> Swap:
    if status not in NEXT_STATUSES.get(swap.status, set()):
        raise ForbiddenTransitionError(swap.status, status)

    return replace(swap, status=status)


def _is_within_tolerance(offer: Offer, swap: Swap, received: Decimal) -> bool:
    return abs(received - swap.deposit_amount) <= swap.deposit_amount * offer.deposit_tolerance


def _all_confirmed(event_type: EventType, required: int) -> NewEvent:
    return NewEvent(event_type, {"count": str(required), "required": str(required)})


def detect_deposit(offer: Offer, swap: Swap, received: Decimal) -> Step:
    detected = NewEvent(EventType.DEPOSIT_DETECTED, {"amount": plain(received), "asset": swap.deposit_asset})

    if not _is_within_tolerance(offer, swap, received):
        return Step(swap, (detected,))

    required = offer.asset(swap.deposit_asset).confirmations

    return Step(move(swap, SwapStatus.CONFIRMING), (detected, confirmations_event(ConfirmedTransfer.DEPOSIT, 0, required)))


def confirm_deposit(offer: Offer, prices_usd: Mapping[str, Decimal], swap: Swap, received: Decimal) -> Step:
    rate = exact_rate(prices_usd[swap.deposit_asset], prices_usd[swap.payout_asset]) if swap.rate is None else swap.rate
    payout = payout_at_rate(received, rate, agreed_fee(offer, swap), offer.asset(swap.payout_asset).decimals)
    paying_out = replace(move(swap, SwapStatus.PAYING_OUT), payout_amount=payout, rate=rate)

    return Step(
        paying_out,
        (
            _all_confirmed(EventType.DEPOSIT_CONFIRMED, offer.asset(swap.deposit_asset).confirmations),
            NewEvent(EventType.RATE_SET, {"amount": plain(payout), "asset": swap.payout_asset}),
        ),
    )


def complete_swap(offer: Offer, swap: Swap) -> Step:
    confirmed = _all_confirmed(EventType.PAYOUT_CONFIRMED, offer.asset(swap.payout_asset).confirmations)

    return Step(move(swap, SwapStatus.COMPLETED), (confirmed, NewEvent(EventType.SWAP_COMPLETED)))
