from decimal import Decimal

import pytest

from cambista.domain.fees import after_network_fee, payout_amount


@pytest.mark.parametrize(
    ("deposit", "prices", "fee", "decimals", "expected"),
    [
        ("0.002", ("1500", "60"), "0.03", 9, "0.0485"),
        ("0.002", ("1500", "60"), "0.04", 9, "0.048"),
        ("1", ("1", "3"), "0.03", 8, "0.32333333"),
        ("1", ("2", "3"), "0", 9, "0.666666666"),
        ("1", ("59.58", "1515.34"), "0.03", 18, "0.038138371586574630"),
    ],
)
def test_the_payout_follows_the_formula_rounded_down(deposit: str, prices: tuple[str, str], fee: str, decimals: int, expected: str) -> None:
    deposit_price, payout_price = map(Decimal, prices)

    assert payout_amount(Decimal(deposit), deposit_price, payout_price, Decimal(fee), decimals) == Decimal(expected)


def test_a_value_a_hair_below_a_step_is_not_rounded_up_on_the_way() -> None:
    almost_three = Decimal("2.9999999999999999999999999999999999")

    assert payout_amount(almost_three, Decimal(1), Decimal(3), Decimal(0), 9) == Decimal("0.999999999")


@pytest.mark.parametrize(
    ("amount", "fee", "left"),
    [
        ("0.5", "0.0001", "0.4999"),
        ("0.0001", "0.0001", "0"),
        ("0.0001", "0.0002", "-0.0001"),
        ("12345678901234567890.123456789012345678", "0.000000000000000001", "12345678901234567890.123456789012345677"),
    ],
)
def test_the_network_fee_is_taken_off_without_rounding(amount: str, fee: str, left: str) -> None:
    assert after_network_fee(Decimal(amount), Decimal(fee)) == Decimal(left)
