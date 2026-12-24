import os
import signal
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from cambista.api.client_address import ClientAddress
from cambista.api.errors import add_error_handlers
from cambista.api.health import health_router
from cambista.api.memory_deposits import memory_deposits_router
from cambista.api.quote import quote_router
from cambista.api.rate_limit import RateLimitMiddleware, RequestLimit
from cambista.api.swaps import swaps_router
from cambista.bot_check.turnstile import TurnstileCheck
from cambista.chains.eth_address import is_eth_address
from cambista.chains.memory import MemoryNetwork
from cambista.chains.sol_address import is_sol_address
from cambista.config import MEMORY_NETWORK_FEES, MEMORY_WALLET_FUNDS, OFFER, Config, load_config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.prices.kraken import KrakenPrices
from cambista.services.deposits import Deposits
from cambista.services.health import Health
from cambista.services.migrations import Migrations
from cambista.services.network_context import NetworkContext
from cambista.services.payments import Payments
from cambista.services.prices import Prices
from cambista.services.quotes import Quotes
from cambista.services.swaps import Swaps
from cambista.services.wallets import Wallets
from cambista.workers.loops import Loop, Loops

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
    from pathlib import Path

    from cambista.bot_check.base import BotCheck
    from cambista.chains.base import ChainAdapter
    from cambista.prices.base import PriceSource


ADDRESS_CHECKS = {"ETH": is_eth_address, "SOL": is_sol_address}


def stop_this_process() -> None:
    signal.raise_signal(signal.SIGTERM)


def utc_now() -> datetime:
    return datetime.now(UTC)


def memory_networks() -> dict[str, MemoryNetwork]:
    return {
        asset.code: MemoryNetwork(asset.code, ADDRESS_CHECKS[asset.code], asset.confirmations, MEMORY_NETWORK_FEES[asset.code], MEMORY_WALLET_FUNDS)
        for asset in OFFER.assets
    }


@dataclass(frozen=True)
class Outside:
    prices: PriceSource
    bot_check: BotCheck
    networks: Mapping[str, ChainAdapter] = field(default_factory=dict[str, "ChainAdapter"])
    clock: Callable[[], datetime] = utc_now


def network_work(database: Database, config: Config, outside: Outside) -> dict[str, Callable[[], Awaitable[None]]]:
    work: dict[str, Callable[[], Awaitable[None]]] = {}

    for asset, network in outside.networks.items():
        context = NetworkContext(asset, network, config.network_timeout_seconds, database, config.offer, outside.clock)
        work[f"{asset} deposit loop"] = Deposits(context, timedelta(seconds=config.watch_window_seconds), config.deposit_limits).run_once
        work[f"{asset} payment loop"] = Payments(context, config.payment_limits).run_once

    return work


def in_memory_networks(outside: Outside) -> dict[str, MemoryNetwork]:
    return {asset: network for asset, network in outside.networks.items() if isinstance(network, MemoryNetwork)}


def background_loops(database: Database, config: Config, outside: Outside) -> list[Loop]:
    prices = Prices(database, outside.prices, config.price_timeout_seconds)
    loops = [Loop("price loop", prices.refresh, config.price_refresh_seconds)]

    async def mine() -> None:
        for network in in_memory_networks(outside).values():
            network.mine()

    if config.memory_networks:
        loops.append(Loop("memory block loop", mine, config.memory_block_seconds))

    for name, work in network_work(database, config, outside).items():
        loops.append(Loop(name, work, config.network_loop_seconds, config.workers_start_delay_seconds, config.loop_stop_grace_seconds))

    return loops


def create_app(
    config: Config,
    outside: Outside,
    migrations_directory: Path = MIGRATIONS_DIRECTORY,
    stop_process: Callable[[], None] = stop_this_process,
) -> FastAPI:
    database = Database(config, migrations_directory)
    migrations = Migrations(database, config.migration_retry_seconds, stop_process)
    loops = Loops(background_loops(database, config, outside), migrations.wait_until_done, config.loop_restart_delay_seconds)
    wallets = Wallets(config, outside.networks, outside.clock)
    swaps = Swaps(database, config, wallets, outside.bot_check, outside.clock)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await database.open()

        try:
            await migrations.start(config.migration_startup_wait_seconds)
            loops.start()

            yield
        finally:
            await loops.stop(config.database_connect_timeout_seconds)
            await wallets.stop(config.database_connect_timeout_seconds)
            await migrations.stop(config.database_connect_timeout_seconds)
            await database.close()

    requests = RequestLimit(
        limit=config.request_limit,
        window_seconds=config.request_window_seconds,
        max_addresses=config.request_limit_max_addresses,
        clock=outside.clock,
    )
    client_address = ClientAddress(config.client_address_header, config.request_limit_ipv6_prefix_bits)
    app = FastAPI(title="cambista-swap", lifespan=lifespan)
    app.add_middleware(RateLimitMiddleware, requests=requests, client_address=client_address)
    app.add_middleware(CORSMiddleware, allow_origins=[config.frontend_origin], allow_methods=["GET", "POST"])
    add_error_handlers(app)
    app.include_router(health_router(Health(database, migrations, config.health_timeout_seconds)))
    app.include_router(quote_router(Quotes(database, config.offer, wallets, outside.clock), config.offer))
    app.include_router(swaps_router(swaps, config.offer, config.contact_email, config.max_request_body_bytes))

    if payers := {asset: network.pay for asset, network in in_memory_networks(outside).items()}:
        app.include_router(memory_deposits_router(payers, config.offer.amount_format, config.max_request_body_bytes))

    return app


def create_app_from_environment() -> FastAPI:
    config = load_config(os.environ)

    prices = KrakenPrices(config.price_url, config.price_timeout_seconds)
    bot_check = TurnstileCheck(config.turnstile_url, config.turnstile_secret_key, config.bot_check_timeout_seconds)
    networks = memory_networks() if config.memory_networks else {}

    return create_app(config, Outside(prices, bot_check, networks))
