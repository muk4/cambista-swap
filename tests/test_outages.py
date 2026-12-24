import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import session
from failing_payments import OTHER_ETH, BreakingNetwork, assert_paid_out_once, failing, force, let_time_pass
from interfering_network import InterferingNetwork, meeting, provider_down
from partial_reads import limit_reads
from serving import eventually, outside_world, serving
from swapping import ETH_TO_SOL, REFUND_ETH, SOL_TO_ETH, create, refusal, swapping, told
from vanishing_deposits import DAY

from cambista.chains.base import ProviderUnavailableError, RejectedError, TxKind
from cambista.config import PAYMENT_LIMITS, Config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Callable

    from httpx import AsyncClient
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

MINUTE = 60
HOUR = 3600
PASS = Config.network_loop_seconds
LONG_ENOUGH = Config.outage_seconds
DOWN = "SELECT asset FROM chain_state WHERE down_since IS NOT NULL ORDER BY asset"
SILENT = "SELECT asset FROM chain_state WHERE silent_since IS NOT NULL ORDER BY asset"
NEXT_ATTEMPTS = "SELECT to_char(next_attempt_at AT TIME ZONE 'UTC', 'DD HH24:MI:SS') FROM payments ORDER BY id"


def go_silent(network: InterferingNetwork) -> None:
    network.before["find_deposits"] = failing(ProviderUnavailableError("no answer"))


def stand_still(network: InterferingNetwork) -> None:
    network.stands_still = True


def recover(network: InterferingNetwork) -> None:
    network.before.clear()
    network.stands_still = False


OUTAGES = pytest.mark.parametrize("break_down", [go_silent, stand_still])


@dataclass(frozen=True)
class Broken:
    stage: Stage
    network: BreakingNetwork
    copy: Copy

    async def read(self, asset: str = "ETH") -> None:
        await asyncio.gather(self.copy.find_deposits(asset), return_exceptions=True)

    async def read_for(self, seconds: float, step: float = 30) -> None:
        for _ in range(round(seconds / step)):
            self.stage.clock.advance(step)
            await self.read()

    async def close(self, break_down: Callable[[InterferingNetwork], None] = go_silent) -> None:
        break_down(self.network)
        await self.read()
        await self.read_for(LONG_ENOUGH)
        assert await self.stage.column(DOWN) == ["ETH"]

    async def queue_a_payout_without_funds(self) -> dict[str, str]:
        self.network.broken[REFUND_ETH] = RejectedError("no funds")
        swap = await self.stage.queue_payout(self.copy, **SOL_TO_ETH)
        await self.copy.pay_out("ETH")

        return swap

    async def reopen(self) -> None:
        recover(self.network)
        await self.copy.find_deposits()
        assert await self.stage.column(DOWN) == []


@pytest.fixture
async def broken(stage: Stage) -> AsyncIterator[Broken]:
    network = BreakingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        yield Broken(stage, network, copy)


async def down_network(client: AsyncClient, pair: dict[str, str]) -> object:
    params = {"deposit_asset": pair["deposit_asset"], "payout_asset": pair["payout_asset"], "rate_type": "floating"}

    return (await client.get("/quote", params=params)).json()["down_network"]


@OUTAGES
@pytest.mark.parametrize("changes", [{}, SOL_TO_ETH], ids=["from ETH", "to ETH"])
async def test_an_outage_stops_new_swaps_in_both_directions_until_it_ends(
    broken: Broken, break_down: Callable[[InterferingNetwork], None], changes: dict[str, str]
) -> None:
    stage, pair = broken.stage, {**ETH_TO_SOL, **changes}
    await broken.close(break_down)

    assert await down_network(stage.client, pair) == "ETH"
    assert told(await create(stage.client, **changes)) == refusal(503, "PROVIDER_DOWN", asset="ETH")
    assert await stage.column("SELECT count(*) FROM swaps") == [0]

    await broken.reopen()
    assert await down_network(stage.client, pair) is None
    assert (await create(stage.client, **changes)).status_code == 201


async def test_the_network_of_the_deposit_is_named_when_both_are_down(broken: Broken) -> None:
    async with session(broken.stage.database_url) as other_copy:
        await other_copy.execute("UPDATE chain_state SET silent_since = now(), down_since = now()")

    for pair in (ETH_TO_SOL, {**ETH_TO_SOL, **SOL_TO_ETH}):
        assert await down_network(broken.stage.client, pair) == pair["deposit_asset"]


async def test_a_network_is_closed_only_after_a_minute_without_one_good_read(broken: Broken) -> None:
    go_silent(broken.network)
    await broken.read()
    await broken.read_for(LONG_ENOUGH - PASS, PASS)
    assert (await broken.stage.column(SILENT), await broken.stage.column(DOWN)) == (["ETH"], [])
    assert (await create(broken.stage.client)).status_code == 201

    await broken.read_for(PASS, PASS)
    assert await broken.stage.column(DOWN) == ["ETH"]


@pytest.mark.parametrize("error", [TimeoutError(), ConnectionError()], ids=["out of time", "lost connection"])
async def test_a_read_that_runs_out_of_time_or_loses_its_connection_is_silence(broken: Broken, error: Exception) -> None:
    broken.network.before["find_deposits"] = failing(error)
    await broken.read()
    await broken.read_for(LONG_ENOUGH)

    assert await broken.stage.column(DOWN) == ["ETH"]


async def test_a_good_read_that_has_not_reached_the_last_block_opens_the_network(broken: Broken) -> None:
    stage = broken.stage
    read_through = "SELECT read_through FROM chain_state WHERE asset = 'ETH'"
    await broken.close()
    before = await stage.column(read_through)
    recover(broken.network)
    for _ in range(3):
        stage.networks["ETH"].pay(OTHER_ETH, Decimal(1))

    limit_reads(stage, 1)
    await broken.read()

    assert (await stage.column(DOWN), await stage.column(read_through)) == ([], before)


async def test_a_read_that_asked_the_provider_nothing_opens_nothing(broken: Broken) -> None:
    await broken.close()
    recover(broken.network)
    broken.network.asks_nothing = True
    await broken.read()

    assert await broken.stage.column(DOWN) == ["ETH"]


async def test_a_bug_in_a_read_is_no_outage(broken: Broken) -> None:
    broken.network.before["find_deposits"] = failing(ValueError("a bug"))
    await broken.read_for(5 * MINUTE)

    assert await broken.stage.column(SILENT) == []


async def test_a_flapping_provider_closes_nothing_and_moves_no_time(broken: Broken) -> None:
    stage = broken.stage
    await broken.queue_a_payout_without_funds()
    before = await stage.column(NEXT_ATTEMPTS)

    for _ in range(20):
        go_silent(broken.network)
        await broken.read_for(LONG_ENOUGH - PASS, PASS)
        assert await stage.column(DOWN) == []
        recover(broken.network)
        await broken.read_for(PASS, PASS)

    assert (await stage.column(SILENT), await stage.column(NEXT_ATTEMPTS)) == ([], before)


@OUTAGES
async def test_the_wait_for_a_retry_goes_on_after_an_outage_where_it_stopped(
    broken: Broken, break_down: Callable[[InterferingNetwork], None]
) -> None:
    stage, network, copy = broken.stage, broken.network, broken.copy
    swap = await broken.queue_a_payout_without_funds()
    await let_time_pass(stage, copy, MINUTE)
    assert await stage.column(NEXT_ATTEMPTS) == ["23 12:15:00"]

    stage.clock.advance(4 * MINUTE)
    await broken.close(break_down)
    await broken.read_for(5 * HOUR, step=600)
    await broken.reopen()
    assert await stage.column(NEXT_ATTEMPTS) == ["23 17:16:00"]

    network.broken.clear()
    await let_time_pass(stage, copy, 5 * MINUTE)
    assert await stage.tx_hashes() == []

    await let_time_pass(stage, copy, MINUTE)
    await stage.finish(copy)
    await assert_paid_out_once(stage, swap)


async def test_an_outage_moves_neither_a_retry_that_was_due_before_it_nor_one_of_another_network(broken: Broken) -> None:
    stage = broken.stage
    await broken.queue_a_payout_without_funds()
    await stage.queue_payout(broken.copy)

    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE payments SET status = 'retry_wait', attempts = 3, next_attempt_at = $1 WHERE asset = 'SOL'", stage.clock.now)
        await owner.execute("UPDATE payments SET next_attempt_at = next_attempt_at + interval '1 hour' WHERE asset = 'SOL'")

    stage.clock.advance(MINUTE)
    before = await stage.column(NEXT_ATTEMPTS)
    await broken.close()
    await broken.reopen()

    assert await stage.column(NEXT_ATTEMPTS) == before == ["23 12:05:00", "23 13:04:00"]


async def test_an_outage_moves_no_retry_further_than_the_longest_wait_from_now_and_none_backwards(broken: Broken) -> None:
    stage, longest = broken.stage, timedelta(minutes=30)
    limits = replace(PAYMENT_LIMITS, retry_waits_seconds=(60, 600, longest.total_seconds()))
    await broken.queue_a_payout_without_funds()
    await broken.queue_a_payout_without_funds()
    await broken.close()
    stage.clock.advance(2 * DAY)
    further = stage.clock.now + timedelta(days=5)

    async with session(stage.database_url) as older_copy:
        await older_copy.execute("UPDATE payments SET next_attempt_at = $1", stage.clock.now + timedelta(minutes=1))
        await older_copy.execute("UPDATE payments SET next_attempt_at = $1 WHERE id = (SELECT max(id) FROM payments)", further)

    stage.clock.advance(DAY)
    recover(broken.network)

    async with stage.copy(replace(stage.config, payment_limits=limits), ETH=broken.network) as current:
        await current.find_deposits()

    assert await stage.column("SELECT next_attempt_at FROM payments ORDER BY id") == [stage.clock.now + longest, further]


async def test_nothing_is_signed_while_a_network_is_down_and_the_payout_goes_out_once_afterwards(broken: Broken) -> None:
    stage, copy = broken.stage, broken.copy
    swap = await stage.queue_payout(copy, **SOL_TO_ETH)
    await broken.close(stand_still)

    await let_time_pass(stage, copy, 3 * HOUR, step=600)
    assert ("sign" in broken.network.calls, await stage.status(swap), await stage.tx_hashes()) == (False, "paying_out", [])

    await broken.reopen()
    await stage.finish(copy)
    await assert_paid_out_once(stage, swap)


async def test_a_payout_of_a_working_network_does_not_wait_for_the_network_of_the_deposit(broken: Broken) -> None:
    swap = await broken.stage.queue_payout(broken.copy)
    await broken.close()

    for _ in range(3):
        await broken.copy.pay_out("SOL")
        broken.stage.networks["SOL"].mine(1)

    assert await broken.stage.status(swap) == "completed"


async def test_the_hour_of_a_sent_payout_stops_while_the_provider_stands_still(broken: Broken) -> None:
    stage, network, copy = broken.stage, broken.network, broken.copy
    network.before["broadcast"] = failing(RejectedError("this node knows nothing"))
    swap = await stage.queue_payout(copy, **SOL_TO_ETH)
    await copy.pay_out("ETH")
    [tx_hash] = await stage.tx_hashes()
    force(stage, str(tx_hash), TxKind.UNKNOWN)

    await broken.close(stand_still)
    await let_time_pass(stage, copy, 5 * HOUR)
    assert await stage.status(swap) == "paying_out"

    await broken.reopen()
    await let_time_pass(stage, copy, HOUR // 2)
    assert await stage.status(swap) == "paying_out"

    await let_time_pass(stage, copy, HOUR // 2 + MINUTE)
    assert (await stage.status(swap), await stage.tx_hashes()) == ("failed", [tx_hash])


async def test_the_24_hours_of_a_deposit_stop_while_the_provider_stands_still(broken: Broken) -> None:
    stage = broken.stage
    swap = await stage.create()
    stage.deposit(swap)
    await broken.read()
    await broken.close(stand_still)
    await broken.read_for(3 * DAY, step=600)

    await broken.reopen()
    assert await stage.status(swap) == "confirming"

    await broken.read_for(DAY - 10 * MINUTE, step=MINUTE)
    assert await stage.status(swap) == "confirming"

    await broken.read_for(10 * MINUTE, step=MINUTE)
    assert await stage.status(swap) == "failed"


async def test_an_outage_does_not_prolong_the_2_hours_and_a_deposit_made_during_it_is_on_time(broken: Broken) -> None:
    stage = broken.stage
    paid, unpaid = await stage.create(), await stage.create()
    await broken.close()
    await broken.read_for(HOUR, step=600)
    stage.deposit(paid)
    await broken.read_for(2 * HOUR, step=600)
    assert [await stage.status(swap) for swap in (paid, unpaid)] == ["waiting_deposit", "waiting_deposit"]

    await broken.reopen()
    assert [await stage.status(swap) for swap in (paid, unpaid)] == ["confirming", "expired"]


async def test_one_copy_that_cannot_reach_the_provider_closes_nothing(broken: Broken) -> None:
    go_silent(broken.network)

    async with broken.stage.copy() as other:
        for _ in range(20):
            await broken.read_for(PASS, PASS)
            await other.find_deposits()
            assert await broken.stage.column(DOWN) == []


async def test_two_copies_that_see_the_end_of_an_outage_move_a_retry_once(broken: Broken) -> None:
    stage, other = broken.stage, InterferingNetwork(broken.stage.networks["ETH"])
    await broken.queue_a_payout_without_funds()
    await broken.close()
    recover(broken.network)
    broken.network.after["find_deposits"] = other.after["find_deposits"] = meeting(2)

    async with stage.copy(ETH=other) as second:
        await asyncio.gather(broken.copy.find_deposits(), second.find_deposits())

    assert (await stage.column(DOWN), await stage.column(NEXT_ATTEMPTS)) == ([], ["23 12:06:00"])


async def test_a_crash_at_the_end_of_an_outage_saves_neither_the_end_nor_the_new_time(broken: Broken) -> None:
    stage = broken.stage
    await broken.queue_a_payout_without_funds()
    await broken.close()
    recover(broken.network)

    for table in ("payments", "chain_state"):
        async with stage.crash_on_writing(table):
            with pytest.raises(asyncpg.RaiseError):
                await broken.copy.find_deposits()

        assert (await stage.column(DOWN), await stage.column(NEXT_ATTEMPTS)) == (["ETH"], ["23 12:05:00"])

    await broken.reopen()
    assert await stage.column(NEXT_ATTEMPTS) == ["23 12:06:00"]


async def test_an_outage_from_before_a_restart_lasts_until_the_first_good_read(broken: Broken) -> None:
    await broken.close()
    stage = broken.stage

    async with serving(Config(database_url=stage.database_url, workers_start_delay_seconds=HOUR)) as restarted:
        assert told(await create(restarted)) == refusal(503, "PROVIDER_DOWN", asset="ETH")

        async with stage.copy() as working:
            await working.find_deposits()

        assert (await create(restarted)).status_code == 201


@asynccontextmanager
async def started_without_ethereum(database_url: str, outage_seconds: float) -> AsyncGenerator[tuple[InterferingNetwork, AsyncClient]]:
    world = outside_world()
    network = InterferingNetwork(world.networks["ETH"])
    network.before["check_testnet"] = provider_down
    config = Config(database_url="", network_loop_seconds=0.02, outage_seconds=outage_seconds)

    async with swapping(database_url, replace(world, networks={**world.networks, "ETH": network}), config) as client:
        yield network, client


async def test_an_outage_at_the_start_closes_only_that_network_and_ends_by_itself(database_url: str) -> None:
    async with started_without_ethereum(database_url, outage_seconds=0.2) as (network, client):

        async def is_told(asset: str | None) -> bool:
            return await down_network(client, ETH_TO_SOL) == asset

        await eventually(lambda: is_told("ETH"))
        assert told(await create(client)) == refusal(503, "PROVIDER_DOWN", asset="ETH")
        assert (await client.get("/health")).text == "DEGRADED: PROVIDER_DOWN ETH"

        network.before.clear()
        await eventually(lambda: is_told(None))
        assert (await create(client)).status_code == 201


async def test_a_network_is_asked_again_also_when_its_silence_cannot_be_saved(database_url: str) -> None:
    async with started_without_ethereum(database_url, LONG_ENOUGH) as (network, _), session(database_url) as owner:
        await owner.execute("ALTER TABLE chain_state RENAME COLUMN silent_since TO gone")
        asked = len(network.calls)
        await eventually(lambda: asyncio.sleep(0, len(network.calls) > asked + 3))
        await owner.execute("ALTER TABLE chain_state RENAME COLUMN gone TO silent_since")
        network.before.clear()
        await eventually(lambda: asyncio.sleep(0, "find_deposits" in network.calls))
