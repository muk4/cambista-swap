import asyncio
import contextlib
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from itertools import count
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest
from database_session import first_column, session
from serving import eventually, outside_world, serving, wait_until_healthy
from stage import staged
from stopping_at_a_step import StoppedAtStep
from swapping import ETH_TO_SOL, PAYOUT_SOL, REFUND_ETH, SOL_TO_ETH, create, price_of_eth
from together import together

from cambista.config import Config
from cambista.db.database import Database
from cambista.main import memory_networks

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Mapping

    from httpx import AsyncClient
    from stage import Copy, Stage
    from tcp_switch import TcpSwitch

    from cambista.chains.base import ChainAdapter

pytestmark = pytest.mark.anyio

DAY_SECONDS = 86_400
STAGES = 4
CONNECTIONS_OF_TWO_COPIES = 12
QUOTE = "/quote?deposit_asset=ETH&payout_asset=SOL&rate_type=floating"
BUSY = Config(
    database_url="",
    network_loop_seconds=0.02,
    price_refresh_seconds=0.02,
    memory_networks=True,
    memory_block_seconds=0.02,
    request_limit=100_000,
)


async def go_through_a_swap(copy: Copy, stage: Stage) -> None:
    await copy.find_deposits()
    stage.networks["ETH"].mine(6)
    await copy.find_deposits()
    await copy.pay_out()
    stage.networks["SOL"].mine()
    await copy.pay_out()


async def stop_at(step: int, copy: Copy, stage: Stage) -> bool:
    work = StoppedAtStep(go_through_a_swap(copy, stage), step)

    async def run() -> None:
        await work

    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.create_task(run())

    return work.is_stopped


async def stop_at_steps(database_url: str, steps: Iterable[int], left_in: set[object]) -> None:
    async with staged(database_url) as stage, stage.copy() as old, stage.copy() as new:
        await old.work()

        for number, step in enumerate(steps, start=1):
            stage.clock.advance(DAY_SECONDS)
            swap = await stage.create(amount="0.002")
            stage.deposit(swap)
            is_stopped = await stop_at(step, old, stage)
            left_in.add(await stage.status(swap))
            await stage.finish(new, passes=3)

            assert await stage.status(swap) == "completed", f"stopped at step {step}"
            assert len(stage.paid_out(swap)) == number, f"stopped at step {step}"

            if not is_stopped:
                break

        assert await stage.tx_hashes() == list(stage.networks["SOL"].received(PAYOUT_SOL))


async def test_a_new_copy_finishes_a_swap_whose_copy_was_stopped_at_any_step(new_database: Callable[[], Awaitable[str]]) -> None:
    left_in: set[object] = set()
    databases = [await new_database() for _ in range(STAGES)]

    await together(
        {
            f"every step from {first} by {STAGES}": stop_at_steps(database, count(first, STAGES), left_in)
            for first, database in enumerate(databases, start=1)
        }
    )

    assert left_in == {"waiting_deposit", "confirming", "paying_out", "completed"}


async def test_a_new_copy_finishes_a_swap_locked_by_a_copy_that_vanished(stage: Stage, database_switch: TcpSwitch) -> None:
    swap = await stage.create()
    stage.deposit(swap)
    vanishing = Database(Config(database_url=database_switch.url, database_idle_in_transaction_timeout_seconds=1))
    await vanishing.open()

    async with vanishing.connection() as connection, stage.copy(Config(database_url="", database_lock_timeout_seconds=0.1)) as new:
        await connection.execute("BEGIN")
        await connection.execute("SELECT FROM swaps FOR UPDATE")
        database_switch.silence()

        async def is_completed() -> bool:
            with contextlib.suppress(Exception):
                await stage.finish(new, passes=1)

            return await stage.status(swap) == "completed"

        await eventually(is_completed)

    await vanishing.close()
    assert stage.paid_out(swap) == ["0.194"]


@asynccontextmanager
async def two_copies(database_url: str, networks: Mapping[str, ChainAdapter]) -> AsyncGenerator[tuple[AsyncClient, AsyncClient]]:
    config = replace(BUSY, database_url=database_url)
    outside = replace(outside_world(), networks=networks)

    async with serving(config, outside=outside) as old, serving(config, outside=outside) as new:
        await asyncio.gather(wait_until_healthy(old), wait_until_healthy(new))
        await price_of_eth(new, "20")

        yield old, new


async def are_completed(database_url: str, swaps: int) -> bool:
    return await first_column(database_url, "SELECT count(*) FROM swaps WHERE status = 'completed'") == [swaps]


async def test_two_copies_running_every_loop_at_once_pay_each_swap_once(database_url: str) -> None:
    networks = memory_networks()
    pairs = [ETH_TO_SOL, SOL_TO_ETH] * 8

    async with two_copies(database_url, networks) as copies:
        for number, pair in enumerate(pairs):
            swap = (await create(copies[number % 2], **pair)).json()
            networks[swap["deposit_asset"]].pay(swap["deposit_address"], Decimal(swap["deposit_amount"]))

        await eventually(lambda: are_completed(database_url, len(pairs)))

    sent = [*networks["SOL"].received(PAYOUT_SOL), *networks["ETH"].received(REFUND_ETH)]
    assert len(sent) == len(pairs)
    assert sorted(sent) == await first_column(database_url, 'SELECT tx_hash FROM payment_txs ORDER BY tx_hash COLLATE "C"')
    assert await first_column(database_url, "SELECT DISTINCT count(*) FROM events WHERE type <> 'confirmations' GROUP BY swap_id, type") == [1]


async def test_two_copies_under_load_fit_within_12_connections(database_url: str, caplog: pytest.LogCaptureFixture) -> None:
    role = f"copies_{uuid.uuid4().hex}"
    address = urlsplit(database_url)
    limited_url = address._replace(netloc=f"{role}:{role}@{address.hostname}:{address.port}").geturl()
    seen: set[int] = set()

    async with session(database_url) as owner:
        await owner.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{role}' CONNECTION LIMIT {CONNECTIONS_OF_TWO_COPIES}")
        await owner.execute(f"GRANT CREATE ON SCHEMA public TO {role}")

        async def connections() -> int:
            return await owner.fetchval("SELECT count(*) FROM pg_stat_activity WHERE usename = $1", role)

        async def are_all_closed() -> bool:
            return await connections() == 0

        async def watch() -> None:
            while True:
                seen.add(await connections())
                await asyncio.sleep(0)

        async with asyncio.TaskGroup() as group:
            watching = group.create_task(watch())

            async with two_copies(limited_url, memory_networks()) as copies:
                swap = (await create(copies[0])).json()
                pages = ["/health", f"/swaps/{swap['id']}", f"/swaps/{swap['id']}/events", QUOTE]

                for _ in range(20):
                    answers = await asyncio.gather(*(copy.get(page) for copy in copies for page in pages * 10))
                    assert {answer.status_code for answer in answers} == {200}

            watching.cancel()

        await eventually(are_all_closed)

    assert max(seen) == CONNECTIONS_OF_TWO_COPIES
    assert "TooManyConnections" not in caplog.text
