from decimal import Decimal

import pytest

from cambista.domain.limits import swap_limits


def test_the_limits_are_in_the_deposit_asset_and_stay_inside_the_dollar_limits() -> None:
    limits = swap_limits(Decimal("1515.34"), Decimal(2), Decimal(50), decimals=18, digits=4)

    assert (limits.minimum, limits.maximum) == (Decimal("0.00132"), Decimal("0.03299"))
    assert limits.minimum * Decimal("1515.34") >= 2
    assert limits.maximum * Decimal("1515.34") <= 50


@pytest.mark.parametrize(
    ("amount", "allowed"),
    [("0.0399", False), ("0.04", True), ("1", True), ("1.0001", False), ("0", False)],
)
def test_an_amount_is_allowed_from_the_minimum_to_the_maximum_inclusive(amount: str, *, allowed: bool) -> None:
    limits = swap_limits(Decimal(50), Decimal(2), Decimal(50), decimals=9, digits=4)

    assert limits.allows(Decimal(amount)) is allowed
