from decimal import Decimal

import pytest

from cambista.domain.fees import payout_amount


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
