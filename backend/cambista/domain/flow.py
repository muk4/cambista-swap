from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from cambista.domain.amounts import plain
from cambista.domain.events import ConfirmedTransfer, EventType, NewEvent, confirmations_event
from cambista.domain.fees import exact_rate, payout_at_rate
from cambista.domain.swap import Swap, SwapReason, SwapStatus, agreed_fee

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from decimal import Decimal

    from cambista.domain.offer import Offer

NEXT_STATUSES = {
    SwapStatus.WAITING_DEPOSIT: {SwapStatus.CONFIRMING, SwapStatus.EXPIRED, SwapStatus.REFUNDING},
    SwapStatus.EXPIRED: {SwapStatus.REFUNDING},
    SwapStatus.CONFIRMING: {SwapStatus.PAYING_OUT},
    SwapStatus.PAYING_OUT: {SwapStatus.COMPLETED, SwapStatus.FAILED},
    SwapStatus.REFUNDING: {SwapStatus.REFUNDED, SwapStatus.FAILED},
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


def _first_deposit_confirmations(offer: Offer, swap: Swap) -> NewEvent:
    return confirmations_event(ConfirmedTransfer.DEPOSIT, 0, offer.asset(swap.deposit_asset).confirmations)


def _all_confirmed(offer: Offer, event_type: EventType, asset: str) -> NewEvent:
    required = str(offer.asset(asset).confirmations)

    return NewEvent(event_type, {"count": required, "required": required})


def _deposit_detected(swap: Swap, received: Decimal) -> NewEvent:
    return NewEvent(EventType.DEPOSIT_DETECTED, {"amount": plain(received), "asset": swap.deposit_asset})


def _payment_failed(of: ConfirmedTransfer) -> NewEvent:
    return NewEvent(EventType.ERROR, {"reason": SwapReason.PAYMENT_FAILED, "of": of})


def _start_refund(offer: Offer, swap: Swap, reason: SwapReason, cause: EventType) -> Step:
    refunding = replace(move(swap, SwapStatus.REFUNDING), reason=reason, watch_until=None)

    return Step(refunding, (NewEvent(cause), _first_deposit_confirmations(offer, swap)))


def detect_deposit(offer: Offer, swap: Swap, received: Decimal) -> Step:
    detected = _deposit_detected(swap, received)

    if swap.status is SwapStatus.EXPIRED:
        refunding = _start_refund(offer, swap, SwapReason.LATE_DEPOSIT, EventType.LATE_DEPOSIT)
    elif _is_within_tolerance(offer, swap, received):
        return Step(move(swap, SwapStatus.CONFIRMING), (detected, _first_deposit_confirmations(offer, swap)))
    else:
        refunding = refund_wrong_amount(offer, swap)

    return Step(refunding.swap, (detected, *refunding.events))


def refund_wrong_amount(offer: Offer, swap: Swap) -> Step:
    return _start_refund(offer, swap, SwapReason.WRONG_AMOUNT, EventType.AMOUNT_OUTSIDE_TOLERANCE)


def expire(swap: Swap, watch_until: datetime) -> Step:
    return Step(replace(move(swap, SwapStatus.EXPIRED), watch_until=watch_until), (NewEvent(EventType.SWAP_EXPIRED),))


def detect_further_deposit(swap: Swap, received: Decimal) -> Step:
    return Step(swap, (_deposit_detected(swap, received),))


def confirm_further_refund(offer: Offer, swap: Swap) -> Step:
    return Step(swap, (_all_confirmed(offer, EventType.REFUND_CONFIRMED, swap.deposit_asset),))


def leave_further_deposit(swap: Swap) -> Step:
    return Step(swap, (NewEvent(EventType.ERROR, {"reason": SwapReason.BELOW_FEE}),))


def give_up_further_refund(swap: Swap) -> Step:
    return Step(swap, (_payment_failed(ConfirmedTransfer.REFUND),))


def confirm_deposit(offer: Offer, prices_usd: Mapping[str, Decimal], swap: Swap, received: Decimal) -> Step:
    rate = exact_rate(prices_usd[swap.deposit_asset], prices_usd[swap.payout_asset]) if swap.rate is None else swap.rate
    payout = payout_at_rate(received, rate, agreed_fee(offer, swap), offer.asset(swap.payout_asset).decimals)
    paying_out = replace(move(swap, SwapStatus.PAYING_OUT), payout_amount=payout, rate=rate)

    return Step(
        paying_out,
        (
            _all_confirmed(offer, EventType.DEPOSIT_CONFIRMED, swap.deposit_asset),
            NewEvent(EventType.RATE_SET, {"amount": plain(payout), "asset": swap.payout_asset}),
        ),
    )


def confirm_deposit_to_refund(offer: Offer, swap: Swap) -> Step:
    return Step(swap, (_all_confirmed(offer, EventType.DEPOSIT_CONFIRMED, swap.deposit_asset),))


def complete_swap(offer: Offer, swap: Swap) -> Step:
    confirmed = _all_confirmed(offer, EventType.PAYOUT_CONFIRMED, swap.payout_asset)

    return Step(move(swap, SwapStatus.COMPLETED), (confirmed, NewEvent(EventType.SWAP_COMPLETED)))


def complete_refund(offer: Offer, swap: Swap) -> Step:
    return Step(move(swap, SwapStatus.REFUNDED), (_all_confirmed(offer, EventType.REFUND_CONFIRMED, swap.deposit_asset),))


def fail_refund_below_fee(swap: Swap) -> Step:
    failed = replace(move(swap, SwapStatus.FAILED), reason=SwapReason.BELOW_FEE)

    return Step(failed, (NewEvent(EventType.ERROR, {"reason": SwapReason.BELOW_FEE}),))


def fail_payment(swap: Swap, of: ConfirmedTransfer) -> Step:
    failed = replace(move(swap, SwapStatus.FAILED), reason=SwapReason.PAYMENT_FAILED)

    return Step(failed, (_payment_failed(of),))
