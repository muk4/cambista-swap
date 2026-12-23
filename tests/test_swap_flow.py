import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from itertools import product

import pytest

from cambista.config import OFFER
from cambista.domain.events import EventType, NewEvent
from cambista.domain.fees import RateType
from cambista.domain.flow import ForbiddenTransitionError, complete_swap, confirm_deposit, detect_deposit, move
from cambista.domain.quote import QuoteRequest, make_quote
from cambista.domain.swap import Swap, SwapStatus

PRICES = {"ETH": Decimal(1600), "SOL": Decimal(80)}
UNEVEN_PRICES = {"ETH": Decimal("1612.37"), "SOL": Decimal("79.13")}
HAPPY_PATH = {
    (SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING),
    (SwapStatus.CONFIRMING, SwapStatus.PAYING_OUT),
    (SwapStatus.PAYING_OUT, SwapStatus.COMPLETED),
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


@pytest.mark.parametrize(("current", "wanted"), [pair for pair in product(SwapStatus, repeat=2) if pair not in HAPPY_PATH])
def test_any_transition_outside_the_happy_path_raises(current: SwapStatus, wanted: SwapStatus) -> None:
    with pytest.raises(ForbiddenTransitionError, match=f"{current} to {wanted}"):
        move(a_swap(current), wanted)


@pytest.mark.parametrize(("current", "wanted"), sorted(HAPPY_PATH))
def test_the_happy_path_is_open(current: SwapStatus, wanted: SwapStatus) -> None:
    assert move(a_swap(current), wanted).status is wanted


@pytest.mark.parametrize("received", ["0.0098", "0.01", "0.0102"])
def test_a_deposit_within_2_percent_starts_the_confirmations(received: str) -> None:
    step = detect_deposit(OFFER, a_swap(SwapStatus.WAITING_DEPOSIT), Decimal(received))

    assert step.swap.status is SwapStatus.CONFIRMING
    assert step.events == (
        NewEvent(EventType.DEPOSIT_DETECTED, {"amount": received, "asset": "ETH"}),
        NewEvent(EventType.CONFIRMATIONS, {"of": "deposit", "count": "0", "required": "6"}),
    )


@pytest.mark.parametrize("received", ["0.009799999999999999", "0.010200000000000001", "0.000000000000000001", "1000"])
def test_a_deposit_outside_2_percent_is_only_noted(received: str) -> None:
    swap = a_swap(SwapStatus.WAITING_DEPOSIT)
    step = detect_deposit(OFFER, swap, Decimal(received))

    assert step.swap == swap
    assert step.events == (NewEvent(EventType.DEPOSIT_DETECTED, {"amount": received, "asset": "ETH"}),)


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
