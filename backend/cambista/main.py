import asyncio
import logging
import os
import signal
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from cambista.api.client_address import ClientAddress
from cambista.api.errors import add_error_handlers
from cambista.api.faucet import faucet_router
from cambista.api.health import health_router
from cambista.api.memory_deposits import memory_deposits_router
from cambista.api.quote import quote_router
from cambista.api.rate_limit import RateLimitMiddleware, RequestLimit
from cambista.api.swaps import swaps_router
from cambista.api.unhandled_errors import UnhandledErrorMiddleware
from cambista.api.wallets import wallets_router
from cambista.bot_check.skipped import SkippedBotCheck
from cambista.bot_check.turnstile import TurnstileCheck
from cambista.chains.btc.keys import BitcoinKeys
from cambista.chains.btc.network import BitcoinNetwork
from cambista.chains.btc.provider import BitcoinProvider
from cambista.chains.btc.replacement import BitcoinReplacement
from cambista.chains.btc_address import is_btc_address
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.network import EthereumNetwork
from cambista.chains.eth.provider import EthereumProvider
from cambista.chains.eth.replacement import EthereumReplacement
from cambista.chains.eth_address import is_eth_address
from cambista.chains.memory import MemoryNetwork
from cambista.chains.sol.keys import SolanaKeys
from cambista.chains.sol.network import SolanaNetwork
from cambista.chains.sol.provider import SolanaProvider
from cambista.chains.sol_address import is_sol_address
from cambista.config import (
    BITCOIN,
    ETHEREUM,
    MEMORY_NETWORK_FEES,
    MEMORY_WALLET_FUNDS,
    OFFER,
    BitcoinConfig,
    Config,
    EthereumConfig,
    load_config,
    required,
)
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.own_log import show_own_log
from cambista.prices.kraken import KrakenPrices
from cambista.services.collections import Collections
from cambista.services.deposits import Deposits
from cambista.services.examples import Examples
from cambista.services.faucet import Faucet
from cambista.services.health import Health, Monitored
from cambista.services.health_journal import HealthJournal
from cambista.services.loop_watch import LoopWatch
from cambista.services.migrations import Migrations
from cambista.services.network_checks import NetworkChecks
from cambista.services.network_context import NetworkContext
from cambista.services.outages import Outages
from cambista.services.payments import Payments
from cambista.services.prices import Prices
from cambista.services.quotes import Quotes
from cambista.services.swaps import Swaps
from cambista.services.wallet_states import WalletStates
from cambista.services.wallets import Wallets
from cambista.workers.loops import Loop, Loops

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
    from pathlib import Path

    from cambista.bot_check.base import BotCheck
    from cambista.chains.base import ChainAdapter
    from cambista.domain.offer import Offer
    from cambista.prices.base import PriceSource


ADDRESS_CHECKS = {"ETH": is_eth_address, "SOL": is_sol_address, "BTC": is_btc_address}


def stop_this_process() -> None:
    signal.raise_signal(signal.SIGTERM)


logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


def memory_networks(offer: Offer = OFFER) -> dict[str, MemoryNetwork]:
    return {
        asset.code: MemoryNetwork(asset.code, ADDRESS_CHECKS[asset.code], asset.confirmations, MEMORY_NETWORK_FEES[asset.code], MEMORY_WALLET_FUNDS)
        for asset in offer.offered
    }


def ethereum_provider(config: EthereumConfig, api_key: str) -> EthereumProvider:
    return EthereumProvider(f"{config.provider_url}/{api_key}", config.call_seconds)


def ethereum_network(config: Config) -> EthereumNetwork:
    provider = ethereum_provider(config.ethereum, config.alchemy_api_key)
    payout_keys = EthereumKeys("PAYOUT_SEED", config.payout_seed)
    deposit_keys = EthereumKeys("DEPOSIT_SEED", config.deposit_seed)

    return EthereumNetwork(provider, payout_keys, deposit_keys, is_eth_address, config.ethereum)


def solana_network(config: Config) -> SolanaNetwork:
    provider = SolanaProvider(f"{config.solana.provider_url}/{config.alchemy_api_key}", config.solana.call_seconds)
    payout_keys = SolanaKeys("PAYOUT_SEED", config.payout_seed)
    deposit_keys = SolanaKeys("DEPOSIT_SEED", config.deposit_seed)

    return SolanaNetwork(provider, payout_keys, deposit_keys, is_sol_address, config.solana)


def bitcoin_network(config: Config) -> BitcoinNetwork:
    provider = BitcoinProvider(config.bitcoin)
    payout_keys = BitcoinKeys("PAYOUT_SEED", config.payout_seed, config.bitcoin.network)
    deposit_keys = BitcoinKeys("DEPOSIT_SEED", config.deposit_seed, config.bitcoin.network)

    return BitcoinNetwork(provider, config.bitcoin, payout_keys, deposit_keys, is_btc_address)


NETWORKS = {"ETH": ethereum_network, "SOL": solana_network, "BTC": bitcoin_network}


@asynccontextmanager
async def ethereum_replacement(
    environment: Mapping[str, str], deposit_index: int | None, config: EthereumConfig = ETHEREUM
) -> AsyncGenerator[EthereumReplacement]:
    payout_keys = EthereumKeys("PAYOUT_SEED", required(environment, "PAYOUT_SEED"))
    keys = payout_keys if deposit_index is None else EthereumKeys("DEPOSIT_SEED", required(environment, "DEPOSIT_SEED"))
    provider = ethereum_provider(config, required(environment, "ALCHEMY_API_KEY"))

    try:
        yield EthereumReplacement(provider, keys, deposit_index or 0, payout_keys.address(0), config)
    finally:
        await provider.close()


@asynccontextmanager
async def bitcoin_replacement(
    environment: Mapping[str, str], deposit_index: int | None, config: BitcoinConfig = BITCOIN, *, may_pass_ceiling: bool = False
) -> AsyncGenerator[BitcoinReplacement]:
    name = "PAYOUT_SEED" if deposit_index is None else "DEPOSIT_SEED"
    provider = BitcoinProvider(config)

    try:
        keys = BitcoinKeys(name, required(environment, name), config.network)

        yield BitcoinReplacement(provider, keys, deposit_index, config, may_pass_ceiling=may_pass_ceiling)
    finally:
        await provider.close()


@dataclass(frozen=True)
class Outside:
    prices: PriceSource
    bot_check: BotCheck
    networks: Mapping[str, ChainAdapter] = field(default_factory=dict[str, "ChainAdapter"])
    clock: Callable[[], datetime] = utc_now
    close: tuple[Callable[[], Awaitable[None]], ...] = ()


def outside_networks(config: Config) -> dict[str, ChainAdapter]:
    if config.memory_networks:
        return {**memory_networks(config.offer)}

    if not config.alchemy_api_key:
        return {}

    return {asset.code: NETWORKS[asset.code](config) for asset in config.offer.offered}


def outside_bot_check(config: Config) -> BotCheck:
    if config.is_bot_check_on:
        return TurnstileCheck(config.turnstile_url, config.turnstile_secret_key, config.bot_check_timeout_seconds)

    logger.warning("The bot check is off, so swaps and faucet claims are not checked for bots")

    return SkippedBotCheck()


async def find_and_collect(deposits: Deposits, collections: Collections) -> None:
    if await deposits.run_once():
        await collections.run_once()


def network_outages(database: Database, config: Config, clock: Callable[[], datetime]) -> Outages:
    return Outages(database, clock, config.outage_seconds, config.payment_limits.retry_waits_seconds)


def network_work(
    database: Database, config: Config, outside: Outside, journal: HealthJournal | None = None
) -> dict[str, Callable[[], Awaitable[None]]]:
    work: dict[str, Callable[[], Awaitable[None]]] = {}
    journal = journal or HealthJournal(database, config, outside.clock)
    outages = network_outages(database, config, outside.clock)
    watch_window = timedelta(seconds=config.watch_window_seconds)

    for asset, network in outside.networks.items():
        context = NetworkContext(asset, network, config.network_timeout_seconds, database, config.offer, outside.clock, journal)
        deposits = Deposits(context, watch_window, config.deposit_limits, outages)
        collections = Collections(context, config.collection_limits, config.deposit_limits)
        work[f"{asset} deposit loop"] = partial(find_and_collect, deposits, collections)
        work[f"{asset} payment loop"] = Payments(context, config.payment_limits_of(asset), config.collection_limits, config.deposit_limits).run_once

    return work


def in_memory_networks(outside: Outside) -> dict[str, MemoryNetwork]:
    return {asset: network for asset, network in outside.networks.items() if isinstance(network, MemoryNetwork)}


def background_loops(database: Database, config: Config, outside: Outside, checks: NetworkChecks, journal: HealthJournal) -> list[Loop]:
    prices = Prices(database, outside.prices, config.price_timeout_seconds)
    loops = [Loop("price loop", prices.refresh, config.price_refresh_seconds)]

    async def mine() -> None:
        for network in in_memory_networks(outside).values():
            network.mine()

    if config.memory_networks:
        loops.append(Loop("memory block loop", mine, config.memory_block_seconds))

    times = (config.network_loop_seconds, config.workers_start_delay_seconds, config.loop_stop_grace_seconds)

    for asset, network in outside.networks.items():
        is_checked = partial(checks.wait_until_passed, asset)

        for name, work in network_work(database, config, replace(outside, networks={asset: network}), journal).items():
            loops.append(Loop(name, work, *times, is_checked, asset))

    return loops


def client_addresses(config: Config) -> ClientAddress:
    return ClientAddress(config.client_address_header, config.request_limit_ipv6_prefix_bits)


def add_rate_limit(app: FastAPI, config: Config, clock: Callable[[], datetime], note: Callable[[str], Awaitable[None]]) -> None:
    requests = RequestLimit(
        limit=config.request_limit,
        window_seconds=config.request_window_seconds,
        max_addresses=config.request_limit_max_addresses,
        clock=clock,
    )
    app.add_middleware(RateLimitMiddleware, requests=requests, client_address=client_addresses(config), note=note)


def add_guards(app: FastAPI, config: Config, clock: Callable[[], datetime], journal: HealthJournal) -> None:
    add_rate_limit(app, config, clock, journal.note)
    app.add_middleware(UnhandledErrorMiddleware, note=journal.note)
    app.add_middleware(CORSMiddleware, allow_origins=[config.frontend_origin], allow_methods=["GET", "POST"])
    add_error_handlers(app, journal.note)


def add_routes(app: FastAPI, config: Config, outside: Outside, database: Database, wallets: Wallets) -> None:
    swaps = Swaps(database, config, wallets, outside.bot_check, outside.clock)
    quotes = Quotes(database, config.offer, wallets, outside.clock)
    examples = Examples(database, config, wallets, outside.bot_check, outside.clock, swaps, quotes)
    app.include_router(wallets_router(WalletStates(database, config, wallets, outside.clock), config.offer))
    app.include_router(quote_router(quotes, config.offer))
    app.include_router(swaps_router(swaps, examples, config.offer, config.contact_email, config.max_request_body_bytes))

    if payers := {asset: network.pay for asset, network in in_memory_networks(outside).items()}:
        app.include_router(memory_deposits_router(payers, config.offer.amount_format, config.max_request_body_bytes))


def network_checks(database: Database, config: Config, outside: Outside, stop_process: Callable[[], None]) -> NetworkChecks:
    note_silence = network_outages(database, config, outside.clock).note_silence

    return NetworkChecks(outside.networks, config.network_timeout_seconds, config.network_loop_seconds, note_silence, stop_process)


def create_app(
    config: Config,
    outside: Outside,
    migrations_directory: Path = MIGRATIONS_DIRECTORY,
    stop_process: Callable[[], None] = stop_this_process,
) -> FastAPI:
    database = Database(config, migrations_directory)
    migrations = Migrations(database, config.migration_retry_seconds, stop_process)
    checks = network_checks(database, config, outside, stop_process)
    journal = HealthJournal(database, config, outside.clock)
    watch = LoopWatch(journal, config.loop_silence_seconds)
    wallets = Wallets(config, outside.networks, outside.clock)
    faucet = Faucet(database, config, wallets, outside.bot_check, outside.clock, journal.note)
    work = [
        *background_loops(database, config, outside, checks, journal),
        Loop("faucet claim loop", faucet.forget_old_claims, config.faucet.forget_seconds),
    ]
    loops = Loops(work, migrations.wait_until_done, config.loop_restart_delay_seconds, watch)
    monitored = Monitored(wallets, journal, watch, outside.clock, checks.has_passed)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        try:
            await checks.start()
            await database.open()
            await migrations.start(config.migration_startup_wait_seconds)
            loops.start()

            yield
        finally:
            await loops.stop(config.database_connect_timeout_seconds)
            await wallets.stop(config.database_connect_timeout_seconds)
            await migrations.stop(config.database_connect_timeout_seconds)
            await checks.stop(config.database_connect_timeout_seconds)
            await database.close()
            await asyncio.gather(*(close() for close in outside.close))

    app = FastAPI(title="cambista-swap", lifespan=lifespan)
    add_guards(app, config, outside.clock, journal)
    app.include_router(health_router(Health(database, migrations, config, monitored)))
    add_routes(app, config, outside, database, wallets)
    app.include_router(faucet_router(faucet, config.offer, client_addresses(config), config.max_request_body_bytes))

    return app


def create_app_from_environment() -> FastAPI:
    show_own_log()
    config = load_config(os.environ)

    prices = KrakenPrices(config.price_url, config.price_timeout_seconds)
    bot_check = outside_bot_check(config)
    networks = outside_networks(config)
    close = tuple(network.close for network in networks.values() if isinstance(network, EthereumNetwork | SolanaNetwork | BitcoinNetwork))

    if not close:
        logger.info("No real network is configured")

    return create_app(config, Outside(prices, bot_check, networks, close=close))
