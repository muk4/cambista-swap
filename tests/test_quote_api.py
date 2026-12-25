import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import session
from serving import eventually, serving, wait_until_healthy

from cambista.config import OFFER, Config
from cambista.db.migrator import MIGRATION_LOCK_KEY
from cambista.domain.amounts import AmountFormat
from cambista.prices.memory import MemoryPrices

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from httpx import AsyncClient

    from cambista.domain.offer import Offer

pytestmark = pytest.mark.anyio

PRICES = {"BTC": Decimal(50000), "ETH": Decimal(1600), "SOL": Decimal(80)}
ETH_TO_SOL = {"deposit_asset": "ETH", "payout_asset": "SOL", "rate_type": "floating"}


@asynccontextmanager
async def quoting(database_url: str, source: MemoryPrices, offer: Offer = OFFER) -> AsyncGenerator[AsyncClient]:
    async with serving(Config(database_url=database_url, offer=offer), prices=source) as client:

        async def refreshed() -> bool:
            response = await client.get("/quote", params=ETH_TO_SOL)

            return response.status_code == 200 and response.json()["rate"] == "20"

        await eventually(refreshed)

        yield client


async def test_the_quote_starts_with_about_8_dollars(database_url: str) -> None:
    async with quoting(database_url, MemoryPrices(PRICES)) as client:
        response = await client.get("/quote", params=ETH_TO_SOL)

    assert response.status_code == 200
    assert response.json() == {
        "deposit_amount": "0.005",
        "payout_amount": "0.097",
        "rate": "20",
        "fee": "0.03",
        "minimum": "0.00125",
        "maximum": "0.03125",
        "minimum_usd": "2",
        "maximum_usd": "50",
        "shortage": None,
        "down_network": None,
    }


async def test_a_fixed_rate_costs_4_percent(database_url: str) -> None:
    async with quoting(database_url, MemoryPrices(PRICES)) as client:
        response = await client.get("/quote", params={**ETH_TO_SOL, "rate_type": "fixed", "amount": "0.01"})

    assert (response.json()["fee"], response.json()["payout_amount"]) == ("0.04", "0.192")


@pytest.mark.parametrize("amount", ["0.001", "0.04", "99999999999999999999"])
async def test_an_amount_outside_the_limits_is_a_validation_error_with_the_limits(database_url: str, amount: str) -> None:
    async with quoting(database_url, MemoryPrices(PRICES)) as client:
        response = await client.get("/quote", params={**ETH_TO_SOL, "amount": amount})

    assert response.status_code == 422
    assert response.json() == {
        "code": "VALIDATION",
        "fields": ["amount"],
        "params": {"minimum": "0.00125", "maximum": "0.03125", "minimum_usd": "2", "maximum_usd": "50"},
    }


@pytest.mark.parametrize(
    ("changed", "field"),
    [
        ({"amount": "abc"}, "amount"),
        ({"amount": "1e5"}, "amount"),
        ({"amount": "NaN"}, "amount"),
        ({"amount": "0,01"}, "amount"),
        ({"amount": "-1"}, "amount"),
        ({"amount": "1" * 21}, "amount"),
        ({"rate_type": "guessed"}, "rate_type"),
        ({"deposit_asset": "DOGE"}, "deposit_asset"),
        ({"payout_asset": "DOGE"}, "payout_asset"),
        ({"payout_asset": "ETH"}, "payout_asset"),
    ],
)
async def test_every_rejected_input_has_the_same_error_format(database_url: str, changed: dict[str, str], field: str) -> None:
    async with quoting(database_url, MemoryPrices(PRICES)) as client:
        response = await client.get("/quote", params={**ETH_TO_SOL, **changed})

    assert response.status_code == 422
    assert response.json() == {"code": "VALIDATION", "fields": [field], "params": {}}


async def test_a_missing_parameter_has_the_same_error_format(database_url: str) -> None:
    async with quoting(database_url, MemoryPrices(PRICES)) as client:
        response = await client.get("/quote")

    assert response.status_code == 422
    assert response.json() == {"code": "VALIDATION", "fields": ["deposit_asset", "payout_asset", "rate_type"], "params": {}}


async def test_the_price_comes_from_the_table_and_the_source_is_not_asked_for_a_quote(database_url: str) -> None:
    source = MemoryPrices(PRICES)

    async with quoting(database_url, source) as client:
        source.failure = RuntimeError("Kraken is down")
        source.prices = {**PRICES, "ETH": Decimal(3200)}
        calls = source.calls
        answers = await asyncio.gather(*(client.get("/quote", params=ETH_TO_SOL) for _ in range(5)))

    assert {answer.json()["rate"] for answer in answers} == {"20"}
    assert source.calls == calls


async def test_the_api_description_lists_the_offered_assets(database_url: str) -> None:
    async with serving(Config(database_url=database_url), prices=MemoryPrices(PRICES)) as client:
        schema = (await client.get("/openapi.json")).json()

    parameters = {parameter["name"]: parameter["schema"] for parameter in schema["paths"]["/quote"]["get"]["parameters"]}

    assert parameters["deposit_asset"]["enum"] == ["ETH", "SOL", "BTC"]
    assert parameters["payout_asset"]["enum"] == ["ETH", "SOL", "BTC"]


async def test_a_copy_that_waited_for_the_migrations_has_current_prices_right_after_them(database_url: str) -> None:
    config = Config(database_url=database_url, database_lock_timeout_seconds=0.2, migration_startup_wait_seconds=0.2, migration_retry_seconds=0.1)

    async with session(database_url) as other_copy:
        await other_copy.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)

        async with serving(config, prices=MemoryPrices(PRICES)) as client:
            await other_copy.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)
            await wait_until_healthy(client)

            async def refreshed() -> bool:
                response = await client.get("/quote", params=ETH_TO_SOL)

                return response.json()["rate"] == "20"

            await eventually(refreshed)


@pytest.mark.parametrize(("amount", "status"), [("0.005", 200), ("0.0050", 200), ("0.00500", 422), ("0000.005", 422)])
async def test_the_digits_an_amount_may_have_come_from_the_configuration(database_url: str, amount: str, status: int) -> None:
    offer = replace(OFFER, amount_format=AmountFormat(whole_digits=3, fraction_digits=4))

    async with quoting(database_url, MemoryPrices(PRICES), offer) as client:
        response = await client.get("/quote", params={**ETH_TO_SOL, "amount": amount})

    assert response.status_code == status
