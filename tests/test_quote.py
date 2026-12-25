from decimal import Decimal

import pytest
from bitcoin_switch import WITHOUT_BITCOIN

from cambista.config import OFFER
from cambista.domain.fees import RateType
from cambista.domain.quote import QuoteRequest, make_quote
from cambista.domain.refusal import InvalidInputError

PRICES = {"ETH": Decimal(1600), "SOL": Decimal(80), "BTC": Decimal(50000)}


def asked(deposit: str = "ETH", payout: str = "SOL", rate_type: RateType = RateType.FLOATING, amount: str | None = "0.01") -> QuoteRequest:
    return QuoteRequest(deposit, payout, rate_type, None if amount is None else Decimal(amount))


@pytest.mark.parametrize(("rate_type", "fee", "payout"), [(RateType.FLOATING, "0.03", "0.194"), (RateType.FIXED, "0.04", "0.192")])
def test_a_quote_has_the_payout_the_rate_the_fee_and_the_limits(rate_type: RateType, fee: str, payout: str) -> None:
    quote = make_quote(OFFER, PRICES, asked(rate_type=rate_type))

    assert quote.deposit_amount == Decimal("0.01")
    assert quote.payout_amount == Decimal(payout)
    assert quote.rate == Decimal(20)
    assert quote.fee == Decimal(fee)
    assert (quote.limits.minimum, quote.limits.maximum) == (Decimal("0.00125"), Decimal("0.03125"))


def test_without_an_amount_the_quote_is_for_about_8_dollars_of_the_deposit_asset() -> None:
    assert make_quote(OFFER, PRICES, asked(amount=None)).deposit_amount == Decimal("0.005")
    assert make_quote(OFFER, PRICES, asked("SOL", "ETH", amount=None)).deposit_amount == Decimal("0.1")


def test_digits_the_deposit_asset_cannot_carry_do_not_count_towards_the_payout() -> None:
    quote = make_quote(OFFER, PRICES, asked("SOL", "ETH", amount="0.1000000009999"))

    assert quote.deposit_amount == Decimal("0.1")


@pytest.mark.parametrize("amount", ["0", "0.001249", "0.031251", "99999999999999999999"])
def test_an_amount_outside_the_limits_is_refused_with_the_limits(amount: str) -> None:
    with pytest.raises(InvalidInputError) as refusal:
        make_quote(OFFER, PRICES, asked(amount=amount))

    assert refusal.value.fields == ("amount",)
    assert refusal.value.params == {"minimum": "0.00125", "maximum": "0.03125", "minimum_usd": "2", "maximum_usd": "50"}


@pytest.mark.parametrize(
    ("deposit", "payout", "field"),
    [("BTC", "SOL", "deposit_asset"), ("ETH", "BTC", "payout_asset"), ("ETH", "ETH", "payout_asset"), ("DOGE", "SOL", "deposit_asset")],
)
def test_only_two_different_offered_assets_make_a_pair(deposit: str, payout: str, field: str) -> None:
    with pytest.raises(InvalidInputError) as refusal:
        make_quote(WITHOUT_BITCOIN, PRICES, asked(deposit, payout))

    assert refusal.value.fields == (field,)


@pytest.mark.parametrize(
    ("deposit", "payout", "amount", "expected"),
    [("ETH", "SOL", "0.01", "0.246706915"), ("SOL", "ETH", "0.1", "0.003813837158657463")],
)
def test_the_payout_is_cut_to_the_decimals_of_the_payout_asset(deposit: str, payout: str, amount: str, expected: str) -> None:
    prices = {"ETH": Decimal("1515.34"), "SOL": Decimal("59.58")}

    assert make_quote(OFFER, prices, asked(deposit, payout, amount=amount)).payout_amount == Decimal(expected)
