from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

import pytest

from cambista.domain.amounts import round_down, to_significant_digits


@pytest.mark.parametrize(
    ("amount", "decimals", "expected"),
    [
        ("0.1234567899", 9, "0.123456789"),
        ("0.0000000000000000019", 18, "0.000000000000000001"),
        ("1.999999999", 8, "1.99999999"),
        ("2", 18, "2"),
    ],
)
def test_an_amount_is_cut_to_the_decimals_of_its_asset(amount: str, decimals: int, expected: str) -> None:
    assert round_down(Decimal(amount), decimals) == Decimal(expected)


def test_an_amount_too_long_for_the_default_precision_is_still_cut() -> None:
    assert round_down(Decimal("99999999999999999999.5"), 18) == Decimal("99999999999999999999.5")


@pytest.mark.parametrize(
    ("amount", "digits", "decimals", "rounding", "expected"),
    [
        ("0.001319835812", 4, 18, ROUND_CEILING, "0.00132"),
        ("0.032995895", 4, 18, ROUND_FLOOR, "0.03299"),
        ("0.0052793", 2, 18, ROUND_FLOOR, "0.0052"),
        ("123456.7", 2, 8, ROUND_FLOOR, "120000"),
        ("0.000000123456", 4, 8, ROUND_CEILING, "0.00000013"),
    ],
)
def test_an_amount_is_rounded_to_significant_digits_without_passing_the_decimals(
    amount: str, digits: int, decimals: int, rounding: str, expected: str
) -> None:
    assert to_significant_digits(Decimal(amount), digits, decimals, rounding) == Decimal(expected)
