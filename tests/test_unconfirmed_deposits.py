import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import session
from failing_payments import failing, force
from interfering_network import InterferingNetwork, provider_down, two_meeting_networks
from partial_reads import limit_reads
from vanishing_deposits import (
    DAY,
    FIRST,
    GONE,
    PAYMENTS,
    RARELY_ASKED,
    assert_paid_out_and_nothing_returned,
    detected,
    lose_the_first_and_pay_again,
    lost,
    vanished,
)

from cambista.chains.base import ProviderUnavailableError, TxKind, TxState
from cambista.config import DEPOSIT_LIMITS, Config

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

HOUR = 3600
MINUTE = 60
WINDOW = Config.watch_window_seconds
FIVE_MINUTES = Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, confirm_seconds=5 * MINUTE))
FAILED = "error 24 no_confirmations"
MISSED = [TxState(TxKind.UNKNOWN), TxState(TxKind.DEAD), TxState(TxKind.PENDING), TxState(TxKind.PENDING, 5), TxState(TxKind.REVERTED, 6)]


@pytest.fixture
async def copy(stage: Stage, eth: InterferingNetwork) -> AsyncIterator[Copy]:
    async with stage.copy(RARELY_ASKED, ETH=eth) as running:
        yield running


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
        await wait(stage, copy, DAY - GONE)
        await wait(stage, copy, GONE - 1)
        assert await stage.status(swap) == status

        await wait(stage, copy, 1)
        await copy.find_deposits()

    assert await ending(stage, swap) == ("failed", "no_confirmations")
    assert [line for line in await stage.log(swap) if "error" in line] == [FAILED]
    assert (await stage.column(PAYMENTS), await stage.tx_hashes()) == ([], [])


@pytest.mark.parametrize(("amount", "status"), [("0.01", "paying_out"), ("0.5", "refunding")])
async def test_a_deposit_confirmed_in_the_very_moment_the_24_hours_end_counts(
    stage: Stage, copy: Copy, swap: dict[str, str], amount: str, status: str
) -> None:
    await detected(stage, copy, swap, amount)
    await wait(stage, copy, DAY - 1)
    stage.networks["ETH"].mine(6)
    await wait(stage, copy, 1)

    assert (await stage.status(swap), len(await stage.column(PAYMENTS))) == (status, 1)


async def test_one_unknown_at_the_end_of_the_24_hours_does_not_fail_the_swap(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await detected(stage, copy, swap)
    force(stage, first, TxKind.UNKNOWN)
    seen: list[object] = []

    for seconds in (DAY, GONE - 1, 1):
        await wait(stage, copy, seconds)
        seen.append(await stage.status(swap))

    assert seen == ["confirming", "confirming", "failed"]


async def assert_the_swap_waits_for_a_better_answer(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    assert await stage.status(swap) == "confirming"

    stage.networks["ETH"].forced_states.clear()
    await stage.finish(copy)

    await assert_paid_out_and_nothing_returned(stage, swap)


@pytest.mark.parametrize("first_answer", [TxKind.UNKNOWN, TxKind.DEAD])
async def test_a_lagging_first_answer_loses_no_new_deposit(stage: Stage, copy: Copy, swap: dict[str, str], first_answer: TxKind) -> None:
    await lost(stage, copy, swap)
    second = stage.deposit(swap)
    force(stage, second, first_answer)
    await wait(stage, copy, DAY - GONE)
    await assert_the_swap_waits_for_a_better_answer(stage, copy, swap)


async def test_one_unknown_about_the_only_replacement_does_not_fail_the_swap(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await detected(stage, copy, swap)
    stage.clock.advance(HOUR)
    second = await detected(stage, copy, swap)
    stage.networks["ETH"].forget(first)
    await copy.find_deposits()
    force(stage, second, TxKind.UNKNOWN)
    await wait(stage, copy, DAY - HOUR)
    await assert_the_swap_waits_for_a_better_answer(stage, copy, swap)


async def test_a_further_deposit_confirmed_in_the_pass_that_fails_the_swap_queues_no_refund(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    force(stage, await detected(stage, copy, swap), TxKind.PENDING)
    stage.clock.advance(DAY)
    stage.deposit(swap)
    stage.networks["ETH"].mine(6)
    await copy.find_deposits()

    assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("failed", [])


async def test_the_page_shows_a_failed_swap_without_a_payment(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)
    await wait(stage, copy, DAY)

    body = await stage.read(swap)
    assert (body["received_amount"], body["refund"], body["confirmations"]) == (None, None, {"count": 0, "required": 6})
    assert await stage.log(swap) == [*FIRST, FAILED]


async def test_after_the_failure_nothing_is_sent_for_any_deposit(stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork) -> None:
    first = await detected(stage, copy, swap, "0.5")
    stage.networks["ETH"].forced_states[first] = TxState(TxKind.PENDING)
    stage.deposit(swap, "0.3")
    stage.networks["ETH"].mine(6)
    await wait(stage, copy, DAY)
    assert await stage.status(swap) == "failed"

    stage.networks["ETH"].forced_states.clear()
    stage.deposit(swap)
    eth.calls.clear()
    await stage.finish(copy)

    assert set(eth.calls) == {"find_deposits"}
    assert (await stage.column(PAYMENTS), stage.refunded(swap)) == ([], [])


async def test_a_deposit_found_by_a_read_that_was_under_way_when_the_swap_failed_is_noted_and_never_sent_back(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork
) -> None:
    async with stage.copy(RARELY_ASKED) as other:
        await lost(stage, copy, swap)
        stage.clock.advance(DAY)

        async def fail_in_the_other_copy() -> None:
            eth.before.clear()
            await other.find_deposits()
            assert await stage.status(swap) == "failed"
            stage.deposit(swap, "0.3")

        eth.before["find_deposits"] = fail_in_the_other_copy
        await stage.finish(copy)

    assert await stage.log(swap) == [*FIRST, FAILED, "deposit_detected 0.3 ETH no"]
    assert (await stage.status(swap), await stage.column(PAYMENTS), stage.refunded(swap)) == ("failed", [], [])


async def test_the_24_hours_are_counted_again_for_a_deposit_that_takes_the_place_of_a_lost_one(
    stage: Stage, copy: Copy, swap: dict[str, str]
) -> None:
    await lost(stage, copy, swap)
    await wait(stage, copy, DAY - GONE - 1)
    await lost(stage, copy, swap)
    await wait(stage, copy, DAY - GONE - 1)
    assert await stage.status(swap) == "confirming"

    await wait(stage, copy, 1)

    assert await ending(stage, swap) == ("failed", "no_confirmations")
    assert (await stage.log(swap)).count(FAILED) == 1


async def test_a_new_deposit_found_in_the_very_moment_the_24_hours_end_saves_the_swap(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)
    stage.clock.advance(DAY - GONE)
    stage.deposit(swap)
    await stage.finish(copy)

    await assert_paid_out_and_nothing_returned(stage, swap)


async def fail_after_five_answers(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    for _ in range(4):
        await wait(stage, copy, MINUTE)

    assert await stage.status(swap) == "confirming"

    await wait(stage, copy, MINUTE)
    assert await stage.status(swap) == "failed"


async def test_the_time_runs_while_the_network_answers(stage: Stage, swap: dict[str, str]) -> None:
    async with stage.copy(FIVE_MINUTES) as copy:
        await vanished(stage, copy, swap)
        await fail_after_five_answers(stage, copy, swap)


async def test_a_deposit_noted_long_ago_by_an_older_copy_still_gets_its_time(stage: Stage, swap: dict[str, str]) -> None:
    async with stage.copy(FIVE_MINUTES) as copy:
        await vanished(stage, copy, swap)

        async with session(stage.database_url) as older_copy:
            await older_copy.execute("UPDATE deposits SET confirm_deadline = NULL, answered_at = NULL, gone_since = NULL")

        stage.clock.advance(3 * DAY)
        await fail_after_five_answers(stage, copy, swap)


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


async def test_a_swap_fails_only_after_a_read_that_reached_the_last_block(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)

    for _ in range(3):
        stage.networks["ETH"].pay("memory-eth-someone-else", Decimal(1))

    stage.deposit(swap)
    limit_reads(stage, 1)
    stage.clock.advance(DAY)

    for _ in range(3):
        await copy.find_deposits()
        assert await stage.status(swap) == "confirming"

    await stage.finish(copy)

    await assert_paid_out_and_nothing_returned(stage, swap)


async def test_the_24_hours_are_compared_with_the_start_of_the_read(stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork) -> None:
    await lost(stage, copy, swap)
    stage.clock.advance(DAY - GONE - 1)

    async def pay_while_the_answer_is_on_its_way() -> None:
        eth.after.clear()
        stage.deposit(swap)
        stage.clock.advance(HOUR)

    eth.after["find_deposits"] = pay_while_the_answer_is_on_its_way
    await copy.find_deposits()
    assert await stage.status(swap) == "confirming"

    await stage.finish(copy)

    assert await stage.status(swap) == "completed"


async def test_the_24_hours_end_only_when_the_oldest_answer_came_after_them(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork
) -> None:
    await lost(stage, copy, swap)
    stage.clock.advance(DAY - GONE)
    eth.age_seconds = 1
    await copy.find_deposits()
    assert await stage.status(swap) == "confirming"

    eth.age_seconds = 0
    await copy.find_deposits()
    assert await stage.status(swap) == "failed"


async def test_a_swap_does_not_fail_while_one_of_its_deposits_was_not_asked_about(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork
) -> None:
    async def fail_about_the_second_one() -> None:
        if eth.calls[-2:] == ["deposit_state", "deposit_state"]:
            await provider_down()

    await lost(stage, copy, swap)
    stage.deposit(swap)
    stage.clock.advance(DAY)
    eth.before["deposit_state"] = fail_about_the_second_one
    await copy.find_deposits()
    assert await stage.status(swap) == "confirming"

    eth.before.clear()
    await stage.finish(copy)

    assert await stage.status(swap) == "completed"


@pytest.mark.parametrize("table", ["deposits", "swaps", "events"])
async def test_a_crash_while_a_swap_fails_leaves_nothing_half_done(stage: Stage, copy: Copy, swap: dict[str, str], table: str) -> None:
    await lost(stage, copy, swap)
    stage.clock.advance(DAY)

    async with stage.crash_on_writing(table):
        await asyncio.gather(copy.find_deposits(), return_exceptions=True)

    assert (await stage.status(swap), await stage.log(swap)) == ("confirming", FIRST)
    await copy.find_deposits()

    assert (await stage.status(swap), await stage.log(swap)) == ("failed", [*FIRST, FAILED])


async def test_two_copies_fail_a_swap_once(stage: Stage, copy: Copy, swap: dict[str, str], caplog: pytest.LogCaptureFixture) -> None:
    networks = two_meeting_networks(stage.networks["ETH"])

    await lost(stage, copy, swap)

    stage.clock.advance(DAY)

    async with stage.copy(RARELY_ASKED, ETH=networks[0]) as one, stage.copy(RARELY_ASKED, ETH=networks[1]) as other:
        await asyncio.gather(one.find_deposits(), other.find_deposits())

    assert await stage.log(swap) == [*FIRST, FAILED]
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


async def completed_with_a_lost_deposit(stage: Stage, copy: Copy) -> tuple[dict[str, str], str]:
    swap, old = await lose_the_first_and_pay_again(stage, copy)
    await stage.finish(copy)
    assert await stage.status(swap) == "completed"

    return swap, old


async def test_a_lost_deposit_is_asked_about_on_every_pass_for_24_hours_and_then_once_an_hour(
    stage: Stage, copy: Copy, eth: InterferingNetwork
) -> None:
    await completed_with_a_lost_deposit(stage, copy)
    eth.calls.clear()

    for _ in range(23):
        await wait(stage, copy, HOUR)
        await copy.find_deposits()

    assert eth.calls.count("deposit_state") == 46

    await wait(stage, copy, 30 * DAY)
    eth.calls.clear()

    for _ in range(3 * 6):
        await wait(stage, copy, 10 * MINUTE)

    assert eth.calls.count("deposit_state") == 3


@pytest.mark.parametrize("days", [2, 30])
async def test_a_lost_deposit_that_comes_back_long_after_the_end_is_still_returned(stage: Stage, copy: Copy, days: int) -> None:
    swap, old = await completed_with_a_lost_deposit(stage, copy)
    await wait(stage, copy, WINDOW + 1)

    for _ in range(days):
        await wait(stage, copy, DAY)

    stage.networks["ETH"].bring_back(old)
    stage.networks["ETH"].mine(2)
    await copy.find_deposits()
    assert await stage.column("SELECT confirmations FROM deposits ORDER BY id") == [0, 6]

    await wait(stage, copy, HOUR)
    assert await stage.column("SELECT confirmations FROM deposits ORDER BY id") == [2, 6]
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep queued"]

    stage.networks["ETH"].mine(4)
    await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.0099"])


async def test_a_saved_deadline_moves_with_the_silence_and_the_answer_is_noted(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        await vanished(stage, copy, swap)
        found_at = stage.clock.now
        await wait(stage, copy, HOUR)

    assert await stage.column("SELECT unnest(ARRAY[confirm_deadline, answered_at]) FROM deposits") == [
        found_at + timedelta(seconds=DAY + HOUR - MINUTE),
        found_at + timedelta(seconds=HOUR),
    ]
