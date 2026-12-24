from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from cambista.chains.memory import MemoryNetwork
from cambista.config import Config

if TYPE_CHECKING:
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

DEADLINE = 7200
WINDOW = Config(database_url="").watch_window_seconds
BACKLOG = 6


def limit_reads(stage: Stage, blocks: int | None) -> None:
    network = stage.networks["ETH"]
    assert isinstance(network, MemoryNetwork)
    network.read_limit = blocks


def bury(stage: Stage) -> None:
    for _ in range(BACKLOG):
        stage.networks["ETH"].pay("memory-eth-someone-else", Decimal(1))


async def read_in_parts(stage: Stage, copy: Copy, swap: dict[str, str]) -> list[object]:
    seen: list[object] = []

    for _ in range(BACKLOG + 2):
        await copy.find_deposits()
        seen.append(await stage.status(swap))

    return seen


async def pay_behind_a_backlog_read_after_the_watch_ran_out(stage: Stage, copy: Copy, swap: dict[str, str], amount: str | None = None) -> None:
    bury(stage)
    stage.deposit(swap, amount)
    limit_reads(stage, 1)
    stage.clock.advance(WINDOW + 86400)
    await read_in_parts(stage, copy, swap)
    limit_reads(stage, None)
    await stage.finish(copy)


async def test_a_deposit_made_on_time_at_the_end_of_a_long_backlog_does_not_expire(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        bury(stage)
        stage.deposit(swap)
        limit_reads(stage, 1)
        stage.clock.advance(86400)
        seen = await read_in_parts(stage, copy, swap)
        await stage.finish(copy)

    assert seen[:BACKLOG] == ["waiting_deposit"] * BACKLOG
    assert "expired" not in seen
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], [])


async def test_a_swap_with_no_deposit_is_closed_only_by_the_read_that_ends_the_backlog(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        bury(stage)
        limit_reads(stage, 1)
        stage.clock.advance(DEADLINE)
        seen = await read_in_parts(stage, copy, swap)

    assert seen == ["waiting_deposit"] * (BACKLOG - 1) + ["expired"] * 3


async def test_a_partial_read_does_not_end_the_watching_of_a_finished_swap(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        stage.deposit(swap)
        await stage.finish(copy)
        await pay_behind_a_backlog_read_after_the_watch_ran_out(stage, copy, swap, "0.3")

    assert (await stage.status(swap), stage.refunded(swap)) == ("completed", ["0.2999"])


async def test_an_expired_swap_keeps_its_late_deposit_through_a_long_backlog(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        stage.clock.advance(DEADLINE)
        await copy.find_deposits()
        await pay_behind_a_backlog_read_after_the_watch_ran_out(stage, copy, swap)

    assert (await stage.status(swap), stage.refunded(swap)) == ("refunded", ["0.0099"])


async def test_the_deposits_of_a_partial_read_are_saved_and_not_read_again(stage: Stage) -> None:
    async with stage.copy() as copy:
        first, second = await stage.create(), await stage.create()
        stage.deposit(first)
        bury(stage)
        stage.deposit(second)
        limit_reads(stage, 1)
        await copy.find_deposits()

        assert (await stage.status(first), await stage.status(second)) == ("confirming", "waiting_deposit")
        assert await stage.column("SELECT watch_cursor LIKE '%:1' FROM chain_state WHERE asset = 'ETH'") == [True]
        assert await stage.column("SELECT read_through FROM chain_state WHERE asset = 'ETH'") == [None]
