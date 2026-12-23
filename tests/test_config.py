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
