from dataclasses import replace
from decimal import Decimal

import pytest

from cambista.config import OFFER
from cambista.domain.fees import RateType
from cambista.domain.funds import Commitments, Funds, Wallet
from cambista.domain.quote import Quote, QuoteRequest, Shortage, make_quote
from cambista.domain.refusal import InvalidInputError

PRICES = {"ETH": Decimal(1600), "SOL": Decimal(80)}
NOTHING = Commitments(reserved=Decimal(0), paid_out=Decimal(0), today=Decimal(0))


def funds(balance: str | None, reserved: str = "0", paid_out: str = "0", today: str = "0", paid_out_before: str = "0") -> Funds:
    wallet = None if balance is None else Wallet(Decimal(balance), Decimal(paid_out_before))

    return Funds(Commitments(Decimal(reserved), Decimal(paid_out), Decimal(today)), wallet)


def quote(available: Funds | None, amount: str | None = "0.01", rate_type: RateType = RateType.FLOATING) -> Quote:
    return make_quote(OFFER, PRICES, QuoteRequest("ETH", "SOL", rate_type, None if amount is None else Decimal(amount)), available)


@pytest.mark.parametrize(
    ("known", "available"),
    [
        (funds("1"), "0.9"),
        (funds("1", reserved="0.5"), "0.4"),
        (funds("1", reserved="0.95"), "0"),
        (funds("1", reserved="0.5", paid_out="7", paid_out_before="7"), "0.4"),
        (funds("1", reserved="0.5", paid_out="7.1", paid_out_before="7"), "0.3"),
        (funds("0"), "0"),
        (funds("100"), "6.25"),
        (funds("100", today="6"), "0.25"),
        (funds("100", today="7"), "0"),
        (funds("1", reserved="0.5", today="6"), "0.25"),
        (funds(None), "6.25"),
        (funds(None, reserved="50", today="6"), "0.25"),
    ],
)
def test_what_is_available_is_the_lower_of_the_free_funds_and_the_rest_of_the_daily_limit(known: Funds, available: str) -> None:
    assert known.available(OFFER, Decimal(80)) == Decimal(available)


def test_the_share_and_the_daily_limit_come_from_the_offer() -> None:
    offer = replace(OFFER, wallet_share=Decimal("0.5"), daily_payout_usd=Decimal(80))

    assert funds("1").available(offer, Decimal(80)) == Decimal("0.5")
    assert funds("100").available(offer, Decimal(80)) == Decimal(1)


def test_plenty_of_funds_changes_nothing_in_a_quote() -> None:
    assert quote(funds("100")) == quote(None)
    assert quote(None).shortage is None
    assert quote(None).maximum_usd == Decimal(50)


def test_the_maximum_goes_down_to_what_the_free_funds_can_pay_out() -> None:
    floating = quote(funds("0.3"))
    fixed = quote(funds("0.3"), rate_type=RateType.FIXED)

    assert (floating.limits.minimum, floating.limits.maximum, floating.maximum_usd) == (Decimal("0.00125"), Decimal("0.01391"), Decimal("22.25"))
    assert fixed.limits.maximum == Decimal("0.01406")
    assert (floating.shortage, fixed.shortage) == (None, None)


def test_an_amount_the_funds_do_not_cover_is_quoted_with_the_shortage() -> None:
    short = quote(funds("0.3"), "0.014")

    assert short.shortage == Shortage("SOL", Decimal("0.01391"))
    assert short.payout_amount == Decimal("0.2716")


@pytest.mark.parametrize("amount", ["0.001", "0.04"])
def test_an_amount_outside_the_dollar_limits_is_refused_with_the_lowered_maximum(amount: str) -> None:
    with pytest.raises(InvalidInputError) as refusal:
        quote(funds("0.3"), amount)

    assert refusal.value.params == {"minimum": "0.00125", "maximum": "0.01391", "minimum_usd": "2", "maximum_usd": "22.25"}


@pytest.mark.parametrize("amount", [None, "0.01", "0.0001", "99999999999999999999"])
def test_without_enough_for_the_minimum_the_coin_is_out_whatever_the_amount(amount: str | None) -> None:
    assert quote(funds("0.0269"), amount).shortage == Shortage("SOL", None)


def test_enough_for_exactly_the_minimum_is_not_out() -> None:
    exactly = funds("0.02425", today="0")

    assert quote(replace(exactly, wallet=Wallet(Decimal("0.02425") / Decimal("0.9") + Decimal("1e-20"), Decimal(0))), "0.00125").shortage is None


@pytest.mark.parametrize(("balance", "maximum", "first"), [("0.1", "0.004639", "0.0046"), ("0.0274", "0.001271", "0.00125")])
def test_the_first_amount_is_a_round_one_the_funds_cover(balance: str, maximum: str, first: str) -> None:
    lowered = quote(funds(balance), None)

    assert (lowered.deposit_amount, lowered.limits.maximum, lowered.shortage) == (Decimal(first), Decimal(maximum), None)


@pytest.mark.parametrize("prices", [("1612.37", "79.13"), ("3", "1"), ("1", "3"), ("7", "11")])
@pytest.mark.parametrize("rate_type", list(RateType))
def test_the_lowered_maximum_never_pays_out_more_than_is_available(prices: tuple[str, str], rate_type: RateType) -> None:
    prices_usd = {"ETH": Decimal(prices[0]), "SOL": Decimal(prices[1])}

    for step in range(1, 200):
        known = Funds(NOTHING, Wallet(Decimal(step) * 3 / prices_usd["SOL"], Decimal(0)))
        highest = make_quote(OFFER, prices_usd, QuoteRequest("ETH", "SOL", rate_type, None), known).limits.maximum

        if highest >= make_quote(OFFER, prices_usd, QuoteRequest("ETH", "SOL", rate_type, None)).limits.minimum:
            at_most = make_quote(OFFER, prices_usd, QuoteRequest("ETH", "SOL", rate_type, highest), known)

            assert at_most.shortage is None
            assert at_most.payout_amount <= known.available(OFFER, prices_usd["SOL"])
