from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from database_session import session
from interfering_network import InterferingNetwork, provider_down
from serving import PATIENCE_SECONDS, PRICES, health
from swapping import GOOD_TOKEN, Clock, swapping

from cambista.bot_check.memory import MemoryBotCheck
from cambista.config import Config
from cambista.main import Outside, memory_networks
from cambista.prices.memory import MemoryPrices

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from httpx import AsyncClient

    from cambista.bot_check.base import BotCheck
    from cambista.chains.memory import MemoryNetwork

NEVER_SECONDS = 3600
HOUR = 3600
OK = (200, "OK")
SERVER = Config(
    database_url="",
    workers_start_delay_seconds=NEVER_SECONDS,
    database_connect_timeout_seconds=PATIENCE_SECONDS,
    health_balance_max_age_seconds=0,
    health_event_resolution_seconds=0,
)


def degraded(*problems: str) -> tuple[int, str]:
    return 200, f"DEGRADED: {', '.join(problems)}"


def low(*wallets: str) -> tuple[int, str]:
    return 200, f"LOW: {', '.join(wallets)}"


@dataclass(frozen=True)
class Watched:
    database_url: str
    client: AsyncClient
    networks: dict[str, MemoryNetwork]
    lines: dict[str, InterferingNetwork]
    clock: Clock
    prices: MemoryPrices

    async def health(self) -> tuple[int, str]:
        return await health(self.client)

    async def execute(self, statement: str, *values: object) -> None:
        async with session(self.database_url) as owner:
            await owner.execute(statement, *values)


@asynccontextmanager
async def watched(
    database_url: str,
    config: Config = SERVER,
    bot_check: BotCheck | None = None,
    silent: tuple[str, ...] = (),
    unchecked: tuple[str, ...] = (),
) -> AsyncGenerator[Watched]:
    networks = memory_networks(config.offer)
    lines = {asset: InterferingNetwork(network) for asset, network in networks.items()}
    clock = Clock()

    for asset in silent:
        lines[asset].before["balance"] = provider_down

    for asset in unchecked:
        lines[asset].before["check_testnet"] = provider_down

    prices = MemoryPrices(PRICES)
    outside = Outside(prices, bot_check or MemoryBotCheck(GOOD_TOKEN), lines, clock)

    async with swapping(database_url, outside=outside, config=replace(config, database_url=database_url)) as client:
        yield Watched(database_url, client, networks, lines, clock, prices)
