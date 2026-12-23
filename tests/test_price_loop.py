import asyncio
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import session
from serving import eventually, serving

from cambista.config import Config
from cambista.db.database import Database
from cambista.prices.memory import MemoryPrices
from cambista.services.prices import Prices
from cambista.workers.passes import repeat_forever
from cambista.workers.supervisor import keep_running

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine

pytestmark = pytest.mark.anyio

OFTEN_SECONDS = 0.02


def coins(eth: str) -> dict[str, Decimal]:
    return {"BTC": Decimal(50000), "ETH": Decimal(eth), "SOL": Decimal(80)}


async def stored_eth(database_url: str) -> Decimal:
    async with session(database_url) as connection:
        return await connection.fetchval("SELECT price_usd FROM prices WHERE asset = 'ETH'")


def eth_is(database_url: str, price: str) -> Callable[[], Coroutine[None, None, bool]]:
    async def check() -> bool:
        return await stored_eth(database_url) == Decimal(price)

    return check


@asynccontextmanager
async def running(work: Coroutine[None, None, None]) -> AsyncGenerator[asyncio.Task[None]]:
    task = asyncio.create_task(work)

    try:
        yield task
    finally:
        task.cancel()

        async with asyncio.timeout(5):
            await asyncio.wait({task})


@asynccontextmanager
async def migrated(database_url: str) -> AsyncGenerator[Database]:
    database = Database(Config(database_url=database_url))
    await database.open()

    try:
        await database.migrate()
        yield database
    finally:
        await database.close()


async def test_the_migration_leaves_a_price_for_every_coin(database_url: str) -> None:
    async with migrated(database_url), session(database_url) as connection:
        rows = await connection.fetch("SELECT asset, price_usd > 0 AS is_positive FROM prices ORDER BY asset")

    assert [(row["asset"], row["is_positive"]) for row in rows] == [("BTC", True), ("ETH", True), ("SOL", True)]


async def test_prices_are_saved_right_away_and_then_again_and_again(database_url: str) -> None:
    source = MemoryPrices(coins("1600"))

    async with migrated(database_url) as database:
        prices = Prices(database, source, timeout_seconds=5)

        async with running(repeat_forever("price loop", prices.refresh, interval_seconds=OFTEN_SECONDS)):
            await eventually(eth_is(database_url, "1600"))
            source.prices = coins("1700")
            await eventually(eth_is(database_url, "1700"))


async def test_the_last_price_stays_while_the_source_fails_and_is_replaced_once_it_is_back(database_url: str) -> None:
    source = MemoryPrices(coins("1600"))

    async with (
        migrated(database_url) as database,
        running(repeat_forever("price loop", Prices(database, source, timeout_seconds=5).refresh, interval_seconds=OFTEN_SECONDS)),
    ):
        await eventually(eth_is(database_url, "1600"))
        source.prices = coins("1700")
        source.failure = RuntimeError("Kraken is down")
        calls_before = source.calls
        await eventually(lambda: asyncio.sleep(0, source.calls > calls_before + 2))

        assert await stored_eth(database_url) == Decimal(1600)

        source.failure = None
        await eventually(eth_is(database_url, "1700"))


async def test_a_source_that_never_answers_is_given_up_on_and_asked_again(database_url: str) -> None:
    source = MemoryPrices(coins("1600"))
    source.silent_calls = 2

    async with (
        migrated(database_url) as database,
        running(repeat_forever("price loop", Prices(database, source, timeout_seconds=0.05).refresh, interval_seconds=OFTEN_SECONDS)),
    ):
        await eventually(eth_is(database_url, "1600"))

    assert source.calls >= 3


@pytest.mark.parametrize("crash", [RuntimeError("crash"), asyncio.CancelledError(), None])
async def test_a_loop_that_crashed_or_ended_starts_again(crash: BaseException | None) -> None:
    starts: list[int] = []

    async def work() -> None:
        starts.append(1)

        if len(starts) < 3:
            if crash is not None:
                raise crash

            return

        await asyncio.Event().wait()

    async with running(keep_running("test loop", work, restart_delay_seconds=OFTEN_SECONDS)) as supervisor:
        await eventually(lambda: asyncio.sleep(0, len(starts) == 3))

        assert not supervisor.done()


async def test_stopping_the_supervisor_stops_its_loop() -> None:
    stopped = asyncio.Event()

    async def work() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async with running(keep_running("test loop", work, restart_delay_seconds=OFTEN_SECONDS)):
        await asyncio.sleep(OFTEN_SECONDS)

    assert stopped.is_set()


class Crash(BaseException):
    pass


class SilentPrices:
    def __init__(self) -> None:
        self.asked = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def usd_prices(self) -> dict[str, Decimal]:
        self.asked.set()

        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()

        return {}


async def test_the_running_app_starts_a_crashed_price_loop_again(database_url: str) -> None:
    source = MemoryPrices(coins("1600"))
    source.failure = Crash()

    async with serving(Config(database_url=database_url, loop_restart_delay_seconds=OFTEN_SECONDS), prices=source):
        await eventually(lambda: asyncio.sleep(0, source.calls > 0))
        source.failure = None
        await eventually(eth_is(database_url, "1600"))


async def test_shutting_down_cancels_a_price_source_that_never_answers(database_url: str) -> None:
    source = SilentPrices()

    async with serving(Config(database_url=database_url, database_connect_timeout_seconds=5), prices=source):
        async with asyncio.timeout(5):
            await source.asked.wait()

        shutting_down_at = time.monotonic()

    assert time.monotonic() - shutting_down_at < 2
    assert source.cancelled.is_set()
