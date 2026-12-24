import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import session
from failing_payments import failing
from interfering_network import InterferingNetwork, provider_down, two_meeting_networks

from cambista.chains.base import ProviderUnavailableError, TxKind, TxState
from cambista.config import DEPOSIT_LIMITS, Config

if TYPE_CHECKING:
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

DAY = 86400
HOUR = 3600
MINUTE = 60
WINDOW = Config.watch_window_seconds
RARELY_ASKED = Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, counted_silence_seconds=DAY))
FIRST = ["swap_created", "waiting_for_deposit ETH", "deposit_detected 0.01 ETH", "confirmations 0 deposit 6"]
FAILED = "error 24 no_confirmations"
PAYMENTS = "SELECT kind || ' ' || status FROM payments ORDER BY id"
MISSED = [TxState(TxKind.UNKNOWN), TxState(TxKind.DEAD), TxState(TxKind.PENDING), TxState(TxKind.PENDING, 5), TxState(TxKind.REVERTED, 6)]


async def detected(stage: Stage, copy: Copy, swap: dict[str, str], amount: str | None = None) -> str:
    tx_hash = stage.deposit(swap, amount)
    await copy.find_deposits()

    return tx_hash


async def lost(stage: Stage, copy: Copy, swap: dict[str, str], amount: str | None = None) -> str:
    tx_hash = await detected(stage, copy, swap, amount)
    stage.networks["ETH"].forget(tx_hash)

    return tx_hash


async def wait(stage: Stage, copy: Copy, seconds: float) -> None:
    stage.clock.advance(seconds)
    await copy.find_deposits()


async def ending(stage: Stage, swap: dict[str, str]) -> tuple[object, object]:
    body = await stage.read(swap)

    return body["status"], body["reason"]


def test_the_limits_come_from_the_requirements() -> None:
    assert (DEPOSIT_LIMITS.confirm_seconds, Config(database_url="").deposit_limits) == (DAY, DEPOSIT_LIMITS)


@pytest.mark.parametrize("state", MISSED)
@pytest.mark.parametrize(("amount", "status"), [("0.01", "confirming"), ("0.5", "refunding")])
async def test_a_deposit_not_confirmed_for_exactly_24_hours_fails_the_swap(stage: Stage, state: TxState, amount: str, status: str) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        stage.networks["ETH"].forced_states[await detected(stage, copy, swap, amount)] = state
        await wait(stage, copy, DAY - 1)
        assert await stage.status(swap) == status

        await wait(stage, copy, 1)
        await copy.find_deposits()

    assert await ending(stage, swap) == ("failed", "no_confirmations")
    assert [line for line in await stage.log(swap) if "error" in line] == [FAILED]
    assert (await stage.column(PAYMENTS), await stage.tx_hashes()) == ([], [])


@pytest.mark.parametrize(("amount", "status"), [("0.01", "paying_out"), ("0.5", "refunding")])
async def test_a_deposit_confirmed_in_the_very_moment_the_24_hours_end_counts(stage: Stage, amount: str, status: str) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await detected(stage, copy, swap, amount)
        await wait(stage, copy, DAY - 1)
        stage.networks["ETH"].mine(6)
        await wait(stage, copy, 1)

    assert (await stage.status(swap), len(await stage.column(PAYMENTS))) == (status, 1)


async def test_the_page_shows_a_failed_swap_without_a_payment(stage: Stage) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        await wait(stage, copy, DAY)

    body = await stage.read(swap)
    assert (body["received_amount"], body["refund"], body["confirmations"]) == (None, None, {"count": 0, "required": 6})
    assert await stage.log(swap) == [*FIRST, FAILED]


async def test_after_the_failure_nothing_is_sent_for_any_deposit(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(RARELY_ASKED, ETH=network) as copy:
        swap = await stage.create()
        first = await detected(stage, copy, swap, "0.5")
        stage.networks["ETH"].forced_states[first] = TxState(TxKind.PENDING)
        stage.deposit(swap, "0.3")
        stage.networks["ETH"].mine(6)
        await wait(stage, copy, DAY)
        assert await stage.status(swap) == "failed"

        stage.networks["ETH"].forced_states.clear()
        stage.deposit(swap)
        network.calls.clear()
        await stage.finish(copy)

    assert set(network.calls) == {"find_deposits"}
    assert (await stage.column(PAYMENTS), stage.refunded(swap)) == ([], [])


async def test_the_24_hours_are_counted_again_for_a_deposit_that_takes_the_place_of_a_lost_one(stage: Stage) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        await wait(stage, copy, DAY - 1)
        await lost(stage, copy, swap)
        await wait(stage, copy, DAY - 1)
        assert await stage.status(swap) == "confirming"

        await wait(stage, copy, 1)

    assert await ending(stage, swap) == ("failed", "no_confirmations")
    assert (await stage.log(swap)).count(FAILED) == 1


async def test_a_new_deposit_found_in_the_very_moment_the_24_hours_end_saves_the_swap(stage: Stage) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        stage.clock.advance(DAY)
        stage.deposit(swap)
        await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap)) == ("completed", ["0.194"])


async def test_the_24_hours_run_while_the_network_answers(stage: Stage) -> None:
    async with stage.copy(Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, confirm_seconds=10 * MINUTE))) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)

        for _ in range(9):
            await wait(stage, copy, MINUTE)

        assert await stage.status(swap) == "confirming"
        await wait(stage, copy, MINUTE)

    assert await stage.status(swap) == "failed"


@pytest.mark.parametrize("silent", ["find_deposits", "deposit_state", "nothing, the service is off"])
async def test_an_outage_does_not_count_towards_the_24_hours(stage: Stage, silent: str) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        network.before[silent] = failing(ProviderUnavailableError("no answer"))

        for _ in range(3 if silent in {"find_deposits", "deposit_state"} else 0):
            stage.clock.advance(DAY)
            await asyncio.gather(copy.find_deposits(), return_exceptions=True)

        stage.clock.advance(DAY)
        network.before.clear()
        await copy.find_deposits()
        assert await stage.status(swap) == "confirming"

        stage.deposit(swap)
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"


async def test_a_swap_fails_only_after_a_read_that_reached_the_last_block(stage: Stage) -> None:
    network = stage.networks["ETH"]

    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)

        for _ in range(3):
            network.pay("memory-eth-someone-else", Decimal(1))

        stage.deposit(swap)
        network.read_limit = 1
        stage.clock.advance(DAY)

        for _ in range(3):
            await copy.find_deposits()
            assert await stage.status(swap) == "confirming"

        await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap)) == ("completed", ["0.194"])


async def test_the_24_hours_are_compared_with_the_start_of_the_read(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(RARELY_ASKED, ETH=network) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        stage.clock.advance(DAY - 1)

        async def pay_while_the_answer_is_on_its_way() -> None:
            network.after.clear()
            stage.deposit(swap)
            stage.clock.advance(HOUR)

        network.after["find_deposits"] = pay_while_the_answer_is_on_its_way
        await copy.find_deposits()
        assert await stage.status(swap) == "confirming"

        await stage.finish(copy)

    assert await stage.status(swap) == "completed"


async def test_a_swap_does_not_fail_while_one_of_its_deposits_was_not_asked_about(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(RARELY_ASKED, ETH=network) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        stage.clock.advance(DAY)
        stage.deposit(swap)

        async def fail_about_the_second_one() -> None:
            if network.calls[-2:] == ["deposit_state", "deposit_state"]:
                await provider_down()

        network.before["deposit_state"] = fail_about_the_second_one
        await copy.find_deposits()
        assert await stage.status(swap) == "confirming"

        network.before.clear()
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"


async def test_a_deposit_noted_long_ago_by_an_older_copy_still_gets_its_24_hours(stage: Stage) -> None:
    async with stage.copy(Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, confirm_seconds=5 * MINUTE))) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)

        async with session(stage.database_url) as older_copy:
            await older_copy.execute("UPDATE deposits SET confirm_deadline = NULL, answered_at = NULL")

        stage.clock.advance(3 * DAY)

        for _ in range(4):
            await wait(stage, copy, MINUTE)

        assert await stage.status(swap) == "confirming"
        await wait(stage, copy, MINUTE)

    assert await stage.status(swap) == "failed"


@pytest.mark.parametrize("table", ["deposits", "swaps", "events"])
async def test_a_crash_while_a_swap_fails_leaves_nothing_half_done(stage: Stage, table: str) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        stage.clock.advance(DAY)

        async with stage.crash_on_writing(table):
            await asyncio.gather(copy.find_deposits(), return_exceptions=True)

        assert (await stage.status(swap), await stage.log(swap)) == ("confirming", FIRST)
        await copy.find_deposits()

    assert (await stage.status(swap), await stage.log(swap)) == ("failed", [*FIRST, FAILED])


async def test_two_copies_fail_a_swap_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    networks = two_meeting_networks(stage.networks["ETH"])

    async with stage.copy(RARELY_ASKED) as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)

    stage.clock.advance(DAY)

    async with stage.copy(RARELY_ASKED, ETH=networks[0]) as one, stage.copy(RARELY_ASKED, ETH=networks[1]) as other:
        await asyncio.gather(one.find_deposits(), other.find_deposits())

    assert await stage.log(swap) == [*FIRST, FAILED]
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


async def completed_with_a_lost_deposit(stage: Stage, copy: Copy) -> tuple[dict[str, str], str]:
    swap = await stage.create()
    old = await lost(stage, copy, swap)
    stage.deposit(swap)
    await stage.finish(copy)
    assert await stage.status(swap) == "completed"

    return swap, old


async def test_a_lost_deposit_is_asked_about_on_every_pass_for_24_hours_and_then_once_an_hour(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(RARELY_ASKED, ETH=network) as copy:
        await completed_with_a_lost_deposit(stage, copy)
        network.calls.clear()

        for _ in range(23):
            await wait(stage, copy, HOUR)
            await copy.find_deposits()

        assert network.calls.count("deposit_state") == 46

        await wait(stage, copy, 30 * DAY)
        network.calls.clear()

        for _ in range(3 * 6):
            await wait(stage, copy, 10 * MINUTE)

    assert network.calls.count("deposit_state") == 3


@pytest.mark.parametrize("days", [2, 30])
async def test_a_lost_deposit_that_comes_back_long_after_the_end_is_still_returned(stage: Stage, days: int) -> None:
    async with stage.copy() as copy:
        swap, old = await completed_with_a_lost_deposit(stage, copy)
        await wait(stage, copy, WINDOW + 1)

        for _ in range(days * 24):
            await wait(stage, copy, HOUR)

        stage.networks["ETH"].bring_back(old)
        stage.networks["ETH"].mine(2)
        await wait(stage, copy, HOUR)
        assert await stage.column(PAYMENTS) == ["payout confirmed"]

        stage.networks["ETH"].mine(4)
        await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.0099"])


async def test_a_saved_deadline_moves_with_the_silence_and_the_answer_is_noted(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        await lost(stage, copy, swap)
        found_at = stage.clock.now
        await wait(stage, copy, HOUR)

    assert await stage.column("SELECT unnest(ARRAY[confirm_deadline, answered_at]) FROM deposits") == [
        found_at + timedelta(seconds=DAY + HOUR - MINUTE),
        found_at + timedelta(seconds=HOUR),
    ]
