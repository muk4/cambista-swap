from decimal import Decimal

import pytest

from cambista.config import OFFER, load_config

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


def test_the_contact_address_comes_from_the_environment() -> None:
    addresses = [load_config({"DATABASE_URL": DATABASE_URL, **contact}).contact_email for contact in ({}, {"CONTACT_EMAIL": "us@demo.example"})]

    assert addresses == ["", "us@demo.example"]


def test_prices_are_refreshed_every_60_seconds() -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL}).price_refresh_seconds == 60


def test_the_turnstile_secret_comes_from_the_environment_and_is_not_printed() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL, "TURNSTILE_SECRET_KEY": "made-up-secret"})

    assert config.turnstile_secret_key == "made-up-secret"  # noqa: S105 - made up for this test, opens nothing
    assert "made-up-secret" not in repr(config)


@pytest.mark.parametrize(("switch", "on"), [("true", True), ("", False), ("1", False), ("false", False), ("True", False)])
def test_in_memory_networks_need_the_exact_switch(switch: str, *, on: bool) -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL, "MEMORY_NETWORKS": switch}).memory_networks is on


def test_in_memory_networks_are_off_without_the_switch() -> None:
    assert not load_config({"DATABASE_URL": DATABASE_URL}).memory_networks


def test_the_network_loops_run_every_5_seconds_and_right_away() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL})

    assert (config.network_loop_seconds, config.workers_start_delay_seconds) == (5, 0)


@pytest.mark.parametrize(("delay", "seconds"), [("180", 180), ("0", 0), ("", 0)])
def test_the_start_delay_of_the_network_loops_comes_from_the_environment(delay: str, seconds: int) -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL, "WORKERS_START_DELAY_SECONDS": delay}).workers_start_delay_seconds == seconds


def test_an_unreadable_start_delay_stops_the_start() -> None:
    with pytest.raises(ValueError, match="3m"):
        load_config({"DATABASE_URL": DATABASE_URL, "WORKERS_START_DELAY_SECONDS": "3m"})


def test_the_required_confirmations_come_from_the_requirements() -> None:
    assert {asset.code: asset.confirmations for asset in OFFER.assets} == {"ETH": 6, "SOL": 1, "BTC": 1}


def test_an_address_gets_120_requests_a_minute() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL})

    assert (config.request_limit, config.request_window_seconds) == (120, 60)


@pytest.mark.parametrize(("render", "header"), [("true", "CF-Connecting-IP"), ("", ""), ("false", "")])
def test_the_header_of_the_proxy_is_believed_only_on_render(render: str, header: str) -> None:
    assert load_config({"DATABASE_URL": DATABASE_URL, "RENDER": render}).client_address_header == header


def test_there_are_2_hours_to_deposit_within_2_percent() -> None:
    config = load_config({"DATABASE_URL": DATABASE_URL})

    assert (config.deposit_window_seconds, config.offer.deposit_tolerance) == (7200, Decimal("0.02"))


@pytest.mark.parametrize(
    ("asset", "transaction_page"),
    [
        ("ETH", "https://sepolia.etherscan.io/tx/abc"),
        ("SOL", "https://explorer.solana.com/tx/abc?cluster=devnet"),
        ("BTC", "https://mempool.space/signet/tx/abc"),
    ],
)
def test_every_explorer_shows_the_test_network(asset: str, transaction_page: str) -> None:
    assert OFFER.asset(asset).explorer.format(path="tx/abc") == transaction_page
