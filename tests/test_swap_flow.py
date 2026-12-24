import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from itertools import product

import pytest

from cambista.config import OFFER
from cambista.domain.events import ConfirmedTransfer, EventType, NewEvent
from cambista.domain.fees import RateType
from cambista.domain.flow import (
    ForbiddenTransitionError,
    Step,
    accept_main_deposit,
    complete_refund,
    complete_swap,
    confirm_deposit,
    confirm_deposit_to_refund,
    confirm_further_refund,
    detect_deposit,
    detect_further_deposit,
    expire,
    fail_payment,
    fail_refund_below_fee,
    fail_unconfirmed_deposit,
    leave_further_deposit,
    move,
    refund_wrong_amount,
)
from cambista.domain.quote import QuoteRequest, make_quote
from cambista.domain.swap import FURTHER_REFUND_STATUSES, Swap, SwapReason, SwapStatus

A_LATER_TIME = datetime(2026, 12, 23, 18, 4, tzinfo=UTC)
PRICES = {"ETH": Decimal(1600), "SOL": Decimal(80)}
UNEVEN_PRICES = {"ETH": Decimal("1612.37"), "SOL": Decimal("79.13")}
ALLOWED = {
    (SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING),
    (SwapStatus.CONFIRMING, SwapStatus.PAYING_OUT),
    (SwapStatus.CONFIRMING, SwapStatus.REFUNDING),
    (SwapStatus.CONFIRMING, SwapStatus.FAILED),
    (SwapStatus.PAYING_OUT, SwapStatus.COMPLETED),
    (SwapStatus.PAYING_OUT, SwapStatus.FAILED),
    (SwapStatus.WAITING_DEPOSIT, SwapStatus.REFUNDING),
    (SwapStatus.WAITING_DEPOSIT, SwapStatus.EXPIRED),
    (SwapStatus.WAITING_DEPOSIT, SwapStatus.FAILED),
    (SwapStatus.EXPIRED, SwapStatus.REFUNDING),
    (SwapStatus.REFUNDING, SwapStatus.CONFIRMING),
    (SwapStatus.REFUNDING, SwapStatus.REFUNDED),
    (SwapStatus.REFUNDING, SwapStatus.FAILED),
}


def a_swap(status: SwapStatus, *, rate: str | None = None, fee: str | None = "0.03", rate_type: RateType = RateType.FLOATING) -> Swap:
    return Swap(
        id=uuid.UUID(int=1),
        deposit_asset="ETH",
        payout_asset="SOL",
        rate_type=rate_type,
        status=status,
        deposit_amount=Decimal("0.01"),
        payout_amount=None,
        rate=None if rate is None else Decimal(rate),
        fee=None if fee is None else Decimal(fee),
        payout_address="payout",
        refund_address="refund",
        deposit_index=1,
        deposit_address="deposit",
        expires_at=datetime(2026, 12, 23, tzinfo=UTC),
    )


@pytest.mark.parametrize(("current", "wanted"), [pair for pair in product(SwapStatus, repeat=2) if pair not in ALLOWED])
def test_any_other_transition_raises(current: SwapStatus, wanted: SwapStatus) -> None:
    with pytest.raises(ForbiddenTransitionError, match=f"{current} to {wanted}"):
        move(a_swap(current), wanted)


@pytest.mark.parametrize(("current", "wanted"), sorted(ALLOWED))
def test_an_allowed_transition_goes_through(current: SwapStatus, wanted: SwapStatus) -> None:
    assert move(a_swap(current), wanted).status is wanted


@pytest.mark.parametrize("received", ["0.0098", "0.01", "0.0102"])
def test_a_deposit_within_2_percent_starts_the_confirmations(received: str) -> None:
    step = detect_deposit(OFFER, a_swap(SwapStatus.WAITING_DEPOSIT), Decimal(received))

    assert step.swap.status is SwapStatus.CONFIRMING
    assert step.events == (
        NewEvent(EventType.DEPOSIT_DETECTED, {"amount": received, "asset": "ETH"}),
        NewEvent(EventType.CONFIRMATIONS, {"of": "deposit", "count": "0", "required": "6"}),
    )


REFUND_EVENTS = (NewEvent(EventType.AMOUNT_OUTSIDE_TOLERANCE), NewEvent(EventType.CONFIRMATIONS, {"of": "deposit", "count": "0", "required": "6"}))


@pytest.mark.parametrize("received", ["0.009799999999999999", "0.010200000000000001", "0.000000000000000001", "1000"])
def test_a_deposit_outside_2_percent_starts_a_refund(received: str) -> None:
    step = detect_deposit(OFFER, a_swap(SwapStatus.WAITING_DEPOSIT), Decimal(received))

    assert (step.swap.status, step.swap.reason) == (SwapStatus.REFUNDING, SwapReason.WRONG_AMOUNT)
    assert step.events == (NewEvent(EventType.DEPOSIT_DETECTED, {"amount": received, "asset": "ETH"}), *REFUND_EVENTS)


@pytest.mark.parametrize("received", ["0.01", "0.5"])
def test_a_deposit_to_an_expired_swap_starts_a_refund_whatever_its_amount(received: str) -> None:
    swap = replace(a_swap(SwapStatus.EXPIRED), watch_until=A_LATER_TIME)
    step = detect_deposit(OFFER, swap, Decimal(received))

    assert (step.swap.status, step.swap.reason, step.swap.watch_until) == (SwapStatus.REFUNDING, SwapReason.LATE_DEPOSIT, None)
    assert step.events == (
        NewEvent(EventType.DEPOSIT_DETECTED, {"amount": received, "asset": "ETH"}),
        NewEvent(EventType.LATE_DEPOSIT),
        NewEvent(EventType.CONFIRMATIONS, {"of": "deposit", "count": "0", "required": "6"}),
    )


@pytest.mark.parametrize("swap", [a_swap(SwapStatus.CONFIRMING), replace(a_swap(SwapStatus.REFUNDING), reason=SwapReason.WRONG_AMOUNT)])
@pytest.mark.parametrize(("received", "is_right"), [("0.0098", True), ("0.0102", True), ("0.009799999999999999", False), ("0.5", False)])
def test_the_amount_of_a_deposit_that_takes_the_place_of_a_lost_one_is_checked_again(swap: Swap, received: str, *, is_right: bool) -> None:
    step = accept_main_deposit(OFFER, swap, Decimal(received))
    expected = (SwapStatus.CONFIRMING, None) if is_right else (SwapStatus.REFUNDING, SwapReason.WRONG_AMOUNT)

    assert (step.swap.status, step.swap.reason) == expected
    assert step.events == (REFUND_EVENTS[1:] if is_right else REFUND_EVENTS)


@pytest.mark.parametrize("received", ["0.01", "0.5"])
def test_a_swap_that_had_expired_stays_a_late_refund_whatever_takes_the_place_of_its_deposit(received: str) -> None:
    late = replace(a_swap(SwapStatus.REFUNDING), reason=SwapReason.LATE_DEPOSIT)
    step = accept_main_deposit(OFFER, late, Decimal(received))

    assert (step.swap, step.events) == (late, (NewEvent(EventType.LATE_DEPOSIT), REFUND_EVENTS[1]))


@pytest.mark.parametrize("status", [SwapStatus.CONFIRMING, SwapStatus.REFUNDING])
@pytest.mark.parametrize(("waited", "hours"), [(timedelta(days=1), "24"), (timedelta(minutes=90), "1.5")])
def test_a_deposit_without_confirmations_fails_the_swap_and_says_after_how_long(status: SwapStatus, waited: timedelta, hours: str) -> None:
    step = fail_unconfirmed_deposit(replace(a_swap(status), reason=SwapReason.WRONG_AMOUNT), waited)

    assert (step.swap.status, step.swap.reason) == (SwapStatus.FAILED, SwapReason.NO_CONFIRMATIONS)
    assert step.events == (NewEvent(EventType.ERROR, {"reason": "no_confirmations", "hours": hours}),)


def test_an_expired_swap_keeps_the_time_until_which_it_is_watched() -> None:
    step = expire(a_swap(SwapStatus.WAITING_DEPOSIT), A_LATER_TIME)

    assert (step.swap.status, step.swap.watch_until, step.events) == (SwapStatus.EXPIRED, A_LATER_TIME, (NewEvent(EventType.SWAP_EXPIRED),))


@pytest.mark.parametrize("status", FURTHER_REFUND_STATUSES)
def test_further_deposits_never_change_the_swap(status: SwapStatus) -> None:
    swap = a_swap(status)

    assert [step(swap).swap for step in (leave_further_deposit, partial(confirm_further_refund, OFFER))] == [swap, swap]
    assert detect_further_deposit(swap, Decimal("0.3")) == Step(swap, (NewEvent(EventType.DEPOSIT_DETECTED, {"amount": "0.3", "asset": "ETH"}),))
    assert confirm_further_refund(OFFER, swap).events == (NewEvent(EventType.REFUND_CONFIRMED, {"count": "6", "required": "6"}),)
    assert leave_further_deposit(swap).events == (NewEvent(EventType.ERROR, {"reason": "below_fee"}),)


def test_a_wrong_deposit_that_was_noted_before_only_starts_the_refund() -> None:
    step = refund_wrong_amount(OFFER, a_swap(SwapStatus.WAITING_DEPOSIT))

    assert (step.swap.status, step.swap.reason, step.events) == (SwapStatus.REFUNDING, SwapReason.WRONG_AMOUNT, REFUND_EVENTS)


def test_a_confirmed_deposit_to_refund_sets_no_rate_and_no_payout() -> None:
    swap = a_swap(SwapStatus.REFUNDING)
    step = confirm_deposit_to_refund(OFFER, swap)

    assert step.swap == swap
    assert step.events == (NewEvent(EventType.DEPOSIT_CONFIRMED, {"count": "6", "required": "6"}),)


def test_a_confirmed_refund_ends_the_swap_and_counts_in_the_deposit_network() -> None:
    step = complete_refund(OFFER, a_swap(SwapStatus.REFUNDING))

    assert step.swap.status is SwapStatus.REFUNDED
    assert step.events == (NewEvent(EventType.REFUND_CONFIRMED, {"count": "6", "required": "6"}),)


def test_a_refund_below_the_fee_fails_the_swap_with_its_reason() -> None:
    step = fail_refund_below_fee(a_swap(SwapStatus.REFUNDING))

    assert (step.swap.status, step.swap.reason) == (SwapStatus.FAILED, SwapReason.BELOW_FEE)
    assert step.events == (NewEvent(EventType.ERROR, {"reason": "below_fee"}),)


@pytest.mark.parametrize(("status", "of"), [(SwapStatus.PAYING_OUT, ConfirmedTransfer.PAYOUT), (SwapStatus.REFUNDING, ConfirmedTransfer.REFUND)])
def test_a_failed_payment_fails_the_swap_and_says_which_payment_it_was(status: SwapStatus, of: ConfirmedTransfer) -> None:
    step = fail_payment(a_swap(status), of)

    assert (step.swap.status, step.swap.reason) == (SwapStatus.FAILED, SwapReason.PAYMENT_FAILED)
    assert step.events == (NewEvent(EventType.ERROR, {"reason": "payment_failed", "of": of.value}),)


@pytest.mark.parametrize(("received", "payout"), [("0.0098", "0.19012"), ("0.01", "0.194"), ("0.0102", "0.19788")])
def test_the_payout_follows_the_amount_received(received: str, payout: str) -> None:
    step = confirm_deposit(OFFER, PRICES, a_swap(SwapStatus.CONFIRMING), Decimal(received))

    assert (step.swap.status, step.swap.payout_amount, step.swap.rate) == (SwapStatus.PAYING_OUT, Decimal(payout), Decimal(20))
    assert step.events == (
        NewEvent(EventType.DEPOSIT_CONFIRMED, {"count": "6", "required": "6"}),
        NewEvent(EventType.RATE_SET, {"amount": payout, "asset": "SOL"}),
    )


def test_the_payout_is_rounded_down_to_what_the_asset_can_hold() -> None:
    step = confirm_deposit(OFFER, UNEVEN_PRICES, a_swap(SwapStatus.CONFIRMING), Decimal("0.01"))

    assert step.swap.payout_amount == Decimal("0.197649298")


def test_a_fixed_rate_ignores_the_prices_of_the_day_and_a_floating_one_takes_them() -> None:
    fixed = confirm_deposit(OFFER, PRICES, a_swap(SwapStatus.CONFIRMING, rate="10", rate_type=RateType.FIXED), Decimal("0.01"))
    floating = confirm_deposit(OFFER, PRICES, a_swap(SwapStatus.CONFIRMING), Decimal("0.01"))

    assert (fixed.swap.payout_amount, floating.swap.payout_amount) == (Decimal("0.097"), Decimal("0.194"))


def test_a_fee_changed_in_the_configuration_leaves_open_swaps_alone() -> None:
    step = confirm_deposit(OFFER, PRICES, a_swap(SwapStatus.CONFIRMING, fee="0.5"), Decimal("0.01"))

    assert step.swap.payout_amount == Decimal("0.1")


@pytest.mark.parametrize(("rate_type", "payout"), [(RateType.FLOATING, "0.194"), (RateType.FIXED, "0.192")])
def test_a_swap_saved_by_an_older_version_without_its_fee_takes_the_one_from_the_configuration(rate_type: RateType, payout: str) -> None:
    step = confirm_deposit(OFFER, PRICES, a_swap(SwapStatus.CONFIRMING, fee=None, rate_type=rate_type), Decimal("0.01"))

    assert step.swap.payout_amount == Decimal(payout)


@pytest.mark.parametrize("pair", [("ETH", "SOL"), ("SOL", "ETH")])
@pytest.mark.parametrize("prices", [("1612.37", "79.13"), ("3", "1"), ("1", "3"), ("1599.99123", "60.00017"), ("7", "11")])
def test_a_fixed_rate_pays_out_exactly_what_was_shown_for_exactly_what_was_asked(pair: tuple[str, str], prices: tuple[str, str]) -> None:
    prices_usd = dict(zip(pair, map(Decimal, prices), strict=True))
    decimals = {"ETH": 18, "SOL": 9}
    whole = Decimal(1).scaleb(-decimals[pair[0]])
    lowest = make_quote(OFFER, prices_usd, QuoteRequest(*pair, RateType.FIXED, None)).limits.minimum

    for steps in range(200):
        quote = make_quote(OFFER, prices_usd, QuoteRequest(*pair, RateType.FIXED, lowest + steps * whole))
        order = a_swap(SwapStatus.CONFIRMING, rate=str(quote.exact_rate), fee=str(quote.fee), rate_type=RateType.FIXED)
        swap = replace(order, deposit_asset=pair[0], payout_asset=pair[1], deposit_amount=quote.deposit_amount)

        assert confirm_deposit(OFFER, PRICES, swap, quote.deposit_amount).swap.payout_amount == quote.payout_amount


def test_a_confirmed_payout_completes_the_swap() -> None:
    step = complete_swap(OFFER, a_swap(SwapStatus.PAYING_OUT))

    assert step.swap.status is SwapStatus.COMPLETED
    assert step.events == (
        NewEvent(EventType.PAYOUT_CONFIRMED, {"count": "1", "required": "1"}),
        NewEvent(EventType.SWAP_COMPLETED),
    )
