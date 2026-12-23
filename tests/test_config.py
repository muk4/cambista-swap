from decimal import Decimal

import pytest

from cambista.config import load_config

DATABASE_URL = "postgresql://user:secret-password@db.example:5432/postgres"


def test_the_database_address_is_required() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        load_config({})


def test_nothing_but_the_database_address_is_required() -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL}).database_url == DATABASE_URL


def test_the_frontend_origin_comes_from_the_environment() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL, "FRONTEND_ORIGIN": "https://frontend.example"})

    assert config.frontend_origin == "https://frontend.example"


def test_printing_the_configuration_does_not_show_the_database_password() -> None:
    assert "secret-password" not in repr(load_config({"DATABASE_URL": DATABASE_URL}))


def test_prices_are_refreshed_every_60_seconds() -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL}).price_refresh_seconds == 60


def test_the_turnstile_secret_comes_from_the_environment_and_is_not_printed() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL, "TURNSTILE_SECRET_KEY": "made-up-secret"})

    assert config.turnstile_secret_key == "made-up-secret"  # noqa: S105 - made up for this test, opens nothing
    assert "made-up-secret" not in repr(config)


@pytest.mark.parametrize(("switch", "on"), [("true", True), ("", False), ("1", False), ("false", False), ("True", False)])
def test_in_memory_networks_need_the_exact_switch(switch: str, on: bool) -> None:  # noqa: FBT001 - a test case value
    assert load_config({"DATABASE_URL": DATABASE_URL, "MEMORY_NETWORKS": switch}).memory_networks is on


def test_in_memory_networks_are_off_without_the_switch() -> None:
    assert not load_config({"DATABASE_URL": DATABASE_URL}).memory_networks


def test_an_address_gets_120_requests_a_minute() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL})

    assert (config.request_limit, config.request_window_seconds) == (120, 60)


def test_the_header_of_the_proxy_is_believed_only_when_it_is_named() -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL}).client_address_header == ""
    assert load_config({"DATABASE_URL": DATABASE_URL, "CLIENT_ADDRESS_HEADER": "CF-Connecting-IP"}).client_address_header == "CF-Connecting-IP"


def test_there_are_2_hours_to_deposit_within_2_percent() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL})

    assert (config.deposit_window_seconds, config.offer.deposit_tolerance) == (7200, Decimal("0.02"))
