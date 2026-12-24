import asyncio
import logging
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import session
from failing_payments import OTHER_ETH, PAYOUT, REFUND, TO_OTHER_ETH, TO_THIRD_ETH, BreakingNetwork, let_time_pass, wait_out
from interfering_network import Crash, crash, meeting
from swapping import REFUND_ETH

from cambista.chains.base import AmountBelowFeeError, ProviderDownError, RejectedError

if TYPE_CHECKING:
    from failing_payments import Direction
    from stage import Stage

pytestmark = pytest.mark.anyio

HOURS = 3600
NO_FUNDS = RejectedError("no funds")
PAYMENTS = "SELECT kind || ' ' || status || ' ' || attempts FROM payments ORDER BY id"
ENDING_TIMES = """
    SELECT to_char(created_at, 'HH24:MI') || ' ' || type FROM events
    WHERE type IN ('payout_retrying', 'error') OR type LIKE '%\\_sent' ORDER BY id
"""

PAYMENT_OF_AN_OLDER_COPY = """
    WITH gone AS (DELETE FROM payments RETURNING *)
    INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status)
    SELECT kind, swap_id, deposit_id, asset, to_address, amount, status FROM gone
"""


def story_of_a_failure(name: str) -> list[str]:
    return [f"payout_retrying {count} {name} 3" for count in (1, 2, 3)] + [f"error {name} payment_failed"]


@pytest.mark.parametrize("direction", [PAYOUT, REFUND], ids=str)
@pytest.mark.parametrize("error", [NO_FUNDS, TimeoutError(), ValueError("a bug")], ids=repr)
async def test_a_payment_that_cannot_be_signed_is_tried_after_1_10_and_60_minutes_and_then_fails(
    stage: Stage, direction: Direction, error: Exception
) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = error

    async with stage.copy(ETH=network) as copy:
        swap = await direction.queue(stage, copy)
        await copy.pay_out("ETH")

        for tries, wait in enumerate((60, 600, 3600), start=1):
            stage.clock.advance(wait - 1)
            await copy.pay_out("ETH")
            assert (network.calls.count("sign"), await stage.status(swap)) == (tries, direction.open_status)

            stage.clock.advance(1)
            await copy.pay_out("ETH")
            assert network.calls.count("sign") == tries + 1

        body = await stage.read(swap)
        assert (body["status"], body["reason"]) == ("failed", "payment_failed")

        network.broken.clear()
        await let_time_pass(stage, copy, 3 * HOURS, step=600)

    assert network.calls.count("sign") == 4
    assert (await stage.log(swap))[-4:] == story_of_a_failure(direction.name)
    assert await stage.column(ENDING_TIMES) == ["12:05 payout_retrying", "12:15 payout_retrying", "13:15 payout_retrying", "13:15 error"]
    assert (await stage.tx_hashes(), stage.networks["ETH"].received(REFUND_ETH)) == ([], {})


async def test_a_payout_said_to_be_below_the_fee_every_time_fails_in_the_end(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = AmountBelowFeeError("the fee takes all of it")

    async with stage.copy(ETH=network) as copy:
        swap = await PAYOUT.queue(stage, copy)
        await let_time_pass(stage, copy, 2 * HOURS)

    assert (await stage.status(swap), network.calls.count("sign")) == ("failed", 4)


@pytest.mark.parametrize("direction", [PAYOUT, REFUND], ids=str)
async def test_a_payment_goes_out_as_soon_as_a_retry_can_be_signed(stage: Stage, direction: Direction) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = NO_FUNDS

    async with stage.copy(ETH=network) as copy:
        swap = await direction.queue(stage, copy)
        await wait_out(stage, copy, 60)
        network.broken.clear()
        stage.clock.advance(600)
        await copy.pay_out("ETH")
        assert (await stage.log(swap))[-4:] == [
            f"payout_retrying 1 {direction.name} 3",
            f"payout_retrying 2 {direction.name} 3",
            f"{direction.name}_sent",
            f"confirmations 0 {direction.name} 6",
        ]
        await stage.finish(copy)

    assert await stage.status(swap) == direction.happy_end
    assert len(stage.networks["ETH"].received(REFUND_ETH)) == len(await stage.tx_hashes()) == 1


async def test_a_refund_that_falls_below_the_fee_on_a_retry_says_so(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = NO_FUNDS

    async with stage.copy(ETH=network) as copy:
        swap = await stage.queue_refund(copy)
        await copy.pay_out("ETH")
        network.broken[REFUND_ETH] = AmountBelowFeeError("the fee takes all of it")
        await let_time_pass(stage, copy, 60)

    assert (await stage.read(swap))["reason"] == "below_fee"
    assert (await stage.log(swap))[-2:] == ["payout_retrying 1 refund 3", "error below_fee"]


@pytest.mark.parametrize("error", [NO_FUNDS, TimeoutError(), ValueError("a bug"), ProviderDownError("only here")], ids=repr)
async def test_a_payment_that_always_breaks_holds_nobody_back(stage: Stage, error: Exception) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = error

    async with stage.copy(ETH=network) as copy:
        broken = await PAYOUT.queue(stage, copy)
        second = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await stage.finish(copy)
        third = await stage.queue_payout(copy, **TO_THIRD_ETH)
        await stage.finish(copy)

    assert [await stage.status(swap) for swap in (broken, second, third)] == ["paying_out", "completed", "completed"]


@pytest.mark.parametrize("error", [ProviderDownError("no answer"), TimeoutError(), ConnectionError("refused")], ids=repr)
@pytest.mark.parametrize("direction", [PAYOUT, REFUND], ids=str)
async def test_an_outage_of_several_hours_uses_up_no_attempts(stage: Stage, direction: Direction, error: Exception) -> None:
    network = BreakingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        swap = await direction.queue(stage, copy)
        network.go_down(error)
        await let_time_pass(stage, copy, 5 * HOURS)
        assert (await stage.status(swap), await stage.column(PAYMENTS)) == (direction.open_status, [f"{direction.name} queued 0"])

        network.come_back()
        await stage.finish(copy)

    assert await stage.status(swap) == direction.happy_end


async def test_an_outage_in_the_middle_of_the_retries_costs_none_of_them(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = NO_FUNDS

    async with stage.copy(ETH=network) as copy:
        await PAYOUT.queue(stage, copy)
        await wait_out(stage, copy, 60)
        network.broken.clear()
        network.go_down()
        await let_time_pass(stage, copy, 5 * HOURS)

        assert await stage.column(PAYMENTS) == ["payout retry_wait 2"]


async def test_a_provider_that_fails_only_the_signing_makes_no_payment_fail(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = ProviderDownError("no answer")

    async with stage.copy(ETH=network) as copy:
        await PAYOUT.queue(stage, copy)
        await let_time_pass(stage, copy, 5 * HOURS)

    assert await stage.column(PAYMENTS) == ["payout queued 0"]


async def test_a_network_that_is_down_is_not_asked_about_every_payment(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        for _ in range(3):
            await PAYOUT.queue(stage, copy)

        network.go_down()
        await copy.pay_out("ETH")

    assert network.calls == ["sign", "check_testnet"]


@pytest.mark.parametrize(
    ("waits", "status", "events"),
    [((), "retry_wait 1", 0), ((60,), "retry_wait 2", 1), ((60, 600, 3600), "failed 3", 2)],
    ids=["first", "retry", "last"],
)
async def test_two_copies_count_the_same_failed_signing_once(stage: Stage, waits: tuple[int, ...], status: str, events: int) -> None:
    networks = [BreakingNetwork(stage.networks["ETH"]) for _ in range(2)]

    for network in networks:
        network.broken[REFUND_ETH] = NO_FUNDS

    async with stage.copy(ETH=networks[0]) as old, stage.copy(ETH=networks[1]) as new:
        swap = await PAYOUT.queue(stage, old)

        if waits:
            await wait_out(stage, old, *waits[:-1])
            stage.clock.advance(waits[-1])

        lines = len(await stage.log(swap))
        networks[0].calls.clear()
        networks[0].before["sign"] = networks[1].before["sign"] = meeting(2)
        await asyncio.gather(old.pay_out("ETH"), new.pay_out("ETH"))

    assert [network.calls for network in networks] == [["sign"], ["sign"]]
    assert await stage.column(PAYMENTS) == [f"payout {status}"]
    assert len(await stage.log(swap)) == lines + events


async def test_a_copy_that_signs_late_does_not_send_a_payment_another_copy_has_given_up(stage: Stage) -> None:
    refusing, slow = BreakingNetwork(stage.networks["ETH"]), BreakingNetwork(stage.networks["ETH"])
    refusing.broken[REFUND_ETH] = NO_FUNDS

    async with stage.copy(ETH=refusing) as other, stage.copy(ETH=slow) as copy:
        swap = await PAYOUT.queue(stage, other)
        await wait_out(stage, other, 60, 600)
        stage.clock.advance(3600)
        slow.after["sign"] = lambda: other.pay_out("ETH")
        await copy.pay_out("ETH")

    assert slow.calls == ["sign"]
    assert (await stage.status(swap), await stage.tx_hashes()) == ("failed", [])


@pytest.mark.parametrize(
    ("table", "waits"),
    [
        ("payments", ()),
        *((table, (60,)) for table in ("payments", "events")),
        *((table, (60, 600, 3600)) for table in ("payments", "swaps", "events")),
    ],
    ids=str,
)
async def test_a_crash_while_counting_a_failed_signing_leaves_nothing_half_saved(stage: Stage, table: str, waits: tuple[int, ...]) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = NO_FUNDS

    async with stage.copy(ETH=network) as copy:
        swap = await PAYOUT.queue(stage, copy)

        if waits:
            await wait_out(stage, copy, *waits[:-1])
            stage.clock.advance(waits[-1])

        saved = (await stage.status(swap), await stage.column(PAYMENTS), await stage.log(swap))

        async with stage.crash_on_writing(table):
            with pytest.raises(asyncpg.RaiseError):
                await copy.pay_out("ETH")

        assert (await stage.status(swap), await stage.column(PAYMENTS), await stage.log(swap)) == saved

        await let_time_pass(stage, copy, 2 * HOURS)

    assert await stage.status(swap) == "failed"
    assert (await stage.log(swap))[-4:] == story_of_a_failure("payout")


@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("call", ["sign", "check_testnet"])
async def test_a_crash_around_a_failed_signing_starts_the_count_where_it_was(stage: Stage, moment: str, call: str) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    getattr(network, moment)[call] = crash

    if call == "check_testnet":
        network.broken[REFUND_ETH] = ValueError("a bug")

    async with stage.copy(ETH=network) as copy:
        swap = await PAYOUT.queue(stage, copy)

        with pytest.raises(Crash):
            await copy.pay_out("ETH")

    assert await stage.column(PAYMENTS) == ["payout queued 0"]

    async with stage.copy() as restarted:
        await stage.finish(restarted)

    assert (await stage.status(swap), len(stage.networks["ETH"].received(REFUND_ETH))) == ("completed", 1)


async def test_a_payment_that_waits_is_left_alone_until_its_time_also_after_a_restart(stage: Stage) -> None:
    stage.networks["ETH"].refused_addresses.add(REFUND_ETH)

    async with stage.copy() as copy:
        await PAYOUT.queue(stage, copy)
        await copy.pay_out("ETH")

    stage.networks["ETH"].refused_addresses.clear()
    network = BreakingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as restarted:
        await let_time_pass(stage, restarted, 59, step=59)
        assert network.calls == []
        await let_time_pass(stage, restarted, 1, step=1)

    assert network.calls == ["sign", "broadcast"]


async def test_no_lock_is_held_while_a_broken_signing_is_looked_into(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken[REFUND_ETH] = ValueError("a bug")

    async def take_every_lock() -> None:
        async with session(stage.database_url) as other, other.transaction():
            for table in ("chain_state", "swaps", "payments", "payment_txs"):
                await other.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE NOWAIT")

    network.before["check_testnet"] = take_every_lock

    async with stage.copy(ETH=network) as copy:
        await PAYOUT.queue(stage, copy)
        await copy.pay_out("ETH")

    assert await stage.column(PAYMENTS) == ["payout retry_wait 1"]


async def test_only_a_payment_that_broke_by_itself_is_an_error_in_the_log(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    network = BreakingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        await PAYOUT.queue(stage, copy)
        network.go_down()
        await copy.pay_out("ETH")
        assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []

        network.come_back()
        network.broken[REFUND_ETH] = ValueError("a bug")
        await copy.pay_out("ETH")

    assert [record.exc_info is not None for record in caplog.records if record.levelno >= logging.ERROR] == [True]


async def test_a_payment_queued_by_an_older_copy_is_sent(stage: Stage) -> None:
    async with stage.copy() as copy, session(stage.database_url) as older_copy:
        swap = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await older_copy.execute(PAYMENT_OF_AN_OLDER_COPY)
        await stage.finish(copy)

    assert (await stage.status(swap), len(stage.networks["ETH"].received(OTHER_ETH))) == ("completed", 1)
