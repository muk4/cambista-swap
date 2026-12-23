import asyncio
import os
import signal
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from cambista.api.client_address import ClientAddress
from cambista.api.errors import ErrorCode, add_error_handlers, error_responses
from cambista.api.health import health_router
from cambista.api.quote import quote_router
from cambista.api.rate_limit import RateLimitMiddleware, RequestLimit
from cambista.api.swaps import swaps_router
from cambista.bot_check.turnstile import TurnstileCheck
from cambista.chains.eth_address import is_eth_address
from cambista.chains.memory import MemoryNetwork
from cambista.chains.sol_address import is_sol_address
from cambista.config import Config, load_config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.prices.kraken import KrakenPrices
from cambista.services.health import Health
from cambista.services.migrations import Migrations
from cambista.services.prices import Prices
from cambista.services.quotes import Quotes
from cambista.services.swaps import Swaps
from cambista.workers.prices import refresh_prices_forever
from cambista.workers.supervisor import keep_running

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping
    from pathlib import Path

    from cambista.bot_check.base import BotCheck
    from cambista.chains.base import ChainAdapter
    from cambista.prices.base import PriceSource


def stop_this_process() -> None:
    signal.raise_signal(signal.SIGTERM)


def utc_now() -> datetime:
    return datetime.now(UTC)


def memory_networks() -> dict[str, ChainAdapter]:
    return {"ETH": MemoryNetwork("ETH", is_eth_address), "SOL": MemoryNetwork("SOL", is_sol_address)}


@dataclass(frozen=True)
class Outside:
    prices: PriceSource
    bot_check: BotCheck
    networks: Mapping[str, ChainAdapter] = field(default_factory=dict[str, "ChainAdapter"])
    clock: Callable[[], datetime] = utc_now


def create_app(
    config: Config,
    outside: Outside,
    migrations_directory: Path = MIGRATIONS_DIRECTORY,
    stop_process: Callable[[], None] = stop_this_process,
) -> FastAPI:
    database = Database(config, migrations_directory)
    migrations = Migrations(database, config.migration_retry_seconds, stop_process)
    prices = Prices(database, outside.prices, config.price_timeout_seconds)
    swaps = Swaps(database, config, outside.networks, outside.bot_check, outside.clock)

    async def refresh_prices() -> None:
        await migrations.wait_until_done()
        await refresh_prices_forever(prices, config.price_refresh_seconds)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await database.open()

        price_loop: asyncio.Task[None] | None = None

        try:
            await migrations.start(config.migration_startup_wait_seconds)
            price_loop = asyncio.create_task(keep_running("price loop", refresh_prices, config.loop_restart_delay_seconds))

            yield
        finally:
            if price_loop is not None:
                price_loop.cancel()
                await asyncio.wait({price_loop}, timeout=config.database_connect_timeout_seconds)

            await migrations.stop(config.database_connect_timeout_seconds)
            await database.close()

    requests = RequestLimit(
        limit=config.request_limit,
        window_seconds=config.request_window_seconds,
        max_addresses=config.request_limit_max_addresses,
        clock=outside.clock,
    )
    client_address = ClientAddress(config.client_address_header, config.request_limit_ipv6_prefix_bits)
    app = FastAPI(title="cambista-swap", lifespan=lifespan, responses=error_responses(ErrorCode.RATE_LIMITED))
    app.add_middleware(RateLimitMiddleware, requests=requests, client_address=client_address)
    app.add_middleware(CORSMiddleware, allow_origins=[config.frontend_origin], allow_methods=["GET", "POST"])
    add_error_handlers(app)
    app.include_router(health_router(Health(database, migrations, config.health_timeout_seconds)))
    app.include_router(quote_router(Quotes(database, config.offer), config.offer))
    app.include_router(swaps_router(swaps, config.offer, config.max_request_body_bytes))

    return app


def create_app_from_environment() -> FastAPI:
    config = load_config(os.environ)

    prices = KrakenPrices(config.price_url, config.price_timeout_seconds)
    bot_check = TurnstileCheck(config.turnstile_url, config.turnstile_secret_key, config.bot_check_timeout_seconds)
    networks = memory_networks() if config.memory_networks else {}

    return create_app(config, Outside(prices, bot_check, networks))
