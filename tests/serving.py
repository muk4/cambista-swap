import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import TYPE_CHECKING

from httpx import ASGITransport, AsyncClient

from cambista import main
from cambista.bot_check.memory import MemoryBotCheck
from cambista.db.database import MIGRATIONS_DIRECTORY
from cambista.main import Outside, create_app, memory_networks
from cambista.prices.memory import MemoryPrices

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable
    from pathlib import Path

    import pytest

    from cambista.config import Config
    from cambista.prices.base import PriceSource

PATIENCE_SECONDS = 15
POLL_SECONDS = 0.01
PRICES = {"BTC": Decimal(50000), "ETH": Decimal(1600), "SOL": Decimal(80)}


def outside_world(prices: PriceSource | None = None) -> Outside:
    return Outside(prices or MemoryPrices(PRICES), MemoryBotCheck("good-token"), memory_networks())


@asynccontextmanager
async def serving(
    config: Config,
    migrations: Path | None = None,
    prices: PriceSource | None = None,
    outside: Outside | None = None,
) -> AsyncGenerator[AsyncClient]:
    stop_requests: list[str] = []
    world = outside or outside_world(prices)
    app = create_app(config, world, migrations or MIGRATIONS_DIRECTORY, lambda: stop_requests.append("stop"))

    async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client

    assert stop_requests == [], "The server asked to be stopped"


def offline_prices(_url: str, _timeout_seconds: float) -> MemoryPrices:
    return MemoryPrices(PRICES)


@asynccontextmanager
async def serving_from_environment(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AsyncClient]:
    monkeypatch.setattr(main, "KrakenPrices", offline_prices)
    app = main.create_app_from_environment()

    async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await wait_until_healthy(client)

        yield client


async def health(client: AsyncClient) -> tuple[int, str]:
    response = await client.get("/health")

    return response.status_code, response.text


async def wait_until_healthy(client: AsyncClient) -> None:
    async with asyncio.timeout(PATIENCE_SECONDS):
        while True:
            if await health(client) == (200, "OK"):
                return

            await asyncio.sleep(0.05)


async def eventually(check: Callable[[], Awaitable[bool]], patience_seconds: float = PATIENCE_SECONDS) -> None:
    async with asyncio.timeout(patience_seconds):
        while True:
            if await check():
                return

            await asyncio.sleep(POLL_SECONDS)
