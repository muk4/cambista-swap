import asyncio
import logging
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING

import asyncpg
import pytest
from collecting import AFTER_THE_WATCH, collected
from database_session import session
from deposit_steps import (
    CONFIRMING,
    PAYING_OUT,
    PAYOUT_SENT,
    REFUND_QUEUED,
    SECOND_REFUND_QUEUED,
    advance_to,
    finished,
    swap_at,
)
from interfering_network import InterferingNetwork, provider_down, two_meeting_networks
from paid_from import unpaid
from stage import wait_until_blocked

from cambista.chains.base import RejectedError, TxKind, TxState
from cambista.config import Config

if TYPE_CHECKING:
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

WINDOW = Config.watch_window_seconds
FURTHER_STORY = [
    "deposit_detected 0.3 ETH",
    "refund_sent",
    "confirmations 0 refund 6",
    "refund_confirmed 6 6",
]
PAYMENTS = "SELECT kind || ' ' || status FROM payments ORDER BY id"


async def deposit_again(stage: Stage, copy: Copy, end: str = "completed") -> tuple[dict[str, str], str]:
    swap = await finished(stage, copy, end)

    return swap, stage.deposit(swap, "0.3")


def held(stage: Stage, swap: dict[str, str]) -> Decimal:
    return stage.networks["ETH"].held(swap["deposit_address"])


async def fail_every_swap(stage: Stage) -> None:
    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE swaps SET status = 'failed'")


async def assert_paid_and_the_rest_returned(stage: Stage, swap: dict[str, str]) -> None:
    assert await stage.status(swap) == "completed"
    assert (stage.paid_out(swap), stage.refunded(swap)) == (["0.194"], ["0.2999"])
    assert held(stage, swap) + sum(collected(stage)) + len(collected(stage)) * stage.networks["ETH"].fee == Decimal("0.01")
    assert len(await stage.tx_hashes_for_users()) == 2
    payments = "SELECT kind || ' ' || status FROM payments WHERE kind <> 'sweep' ORDER BY kind"
    assert await stage.column(payments) == ["payout confirmed", "refund confirmed"]


@pytest.mark.parametrize("steps", [CONFIRMING, PAYING_OUT, PAYOUT_SENT, [*CONFIRMING, "end"]])
async def test_a_second_deposit_before_during_and_after_the_payout_goes_back(stage: Stage, steps: list[str]) -> None:
    async with stage.copy() as copy:
        swap = await swap_at(stage, copy, steps)
        before = await stage.status(swap)
        stage.deposit(swap, "0.3")
        await copy.find_deposits()
        assert await stage.status(swap) == before

        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)
    assert [line for line in await stage.log(swap) if line in FURTHER_STORY] == FURTHER_STORY
    body = await stage.read(swap)
    assert (body["received_amount"], body["refund"], body["confirmations"]) == ("0.01", None, {"count": 1, "required": 1})


@pytest.mark.parametrize(
    "steps",
    [["wrong"], REFUND_QUEUED, [*REFUND_QUEUED, "ETH payments"], ["wrong", "end"]],
)
async def test_a_second_deposit_before_during_and_after_a_refund_goes_back_too(stage: Stage, steps: list[str]) -> None:
    async with stage.copy() as copy:
        swap = await swap_at(stage, copy, steps)
        stage.deposit(swap, "0.3")
        await stage.finish(copy, passes=6)

    assert (await stage.status(swap), sorted(stage.refunded(swap))) == ("refunded", ["0.2999", "0.4999"])
    assert (held(stage, swap), stage.paid_out(swap)) == (0, [])
    assert (await stage.read(swap))["refund"] == {"received_amount": "0.5", "sent_amount": "0.4999"}


async def test_a_second_refund_waits_until_the_swap_is_done_with_its_own(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        main = stage.deposit(swap, "0.5")
        stage.networks["ETH"].forced_states[main] = TxState(TxKind.PENDING, 1)
        await copy.find_deposits()
        stage.deposit(swap, "0.3")
        await stage.finish(copy)

        assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("refunding", [])


async def test_two_further_deposits_each_go_back_on_their_own(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)
        stage.deposit(swap, "0.01")
        await stage.finish(copy)

    assert sorted(stage.refunded(swap)) == ["0.0099", "0.2999"]
    assert await stage.status(swap) == "completed"


async def test_a_further_deposit_is_not_refunded_until_it_is_confirmed(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, tx_hash = await deposit_again(stage, copy)
        stage.networks["ETH"].forced_states[tx_hash] = TxState(TxKind.PENDING, 5)
        await stage.finish(copy)
        assert (await stage.column(PAYMENTS), stage.refunded(swap)) == (["payout confirmed"], [])

        del stage.networks["ETH"].forced_states[tx_hash]
        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


@pytest.mark.parametrize("amount", ["0.0001", "0.000000000000000001"])
@pytest.mark.parametrize("steps", [CONFIRMING, [*CONFIRMING, "end"]])
async def test_a_further_deposit_below_the_fee_stays_on_the_address(stage: Stage, eth: InterferingNetwork, amount: str, steps: list[str]) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await swap_at(stage, copy, steps)
        stage.deposit(swap, amount)
        await stage.finish(copy)
        eth.calls.clear()
        stage.networks["ETH"].fee = Decimal(0)
        await stage.finish(copy)

    assert "sign" not in eth.calls
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], [])
    assert held(stage, swap) == Decimal("0.01") + Decimal(amount)
    assert await stage.column("SELECT kind || ' ' || status FROM payments ORDER BY kind") == ["payout confirmed", "refund failed"]
    assert "error below_fee" in await stage.log(swap)


async def test_a_refunded_swap_keeps_its_status_when_a_further_deposit_is_below_the_fee(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await finished(stage, copy, "refunded")
        stage.deposit(swap, "0.0001")
        await stage.finish(copy)

    assert (await stage.read(swap))["reason"] == "wrong_amount"
    assert (await stage.status(swap), stage.refunded(swap)) == ("refunded", ["0.4999"])


@pytest.mark.parametrize("state", [TxState(TxKind.DEAD), TxState(TxKind.REVERTED, 6)])
async def test_a_further_refund_that_fails_stays_on_the_address(stage: Stage, eth: InterferingNetwork, state: TxState) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await finished(stage, copy)
        await advance_to(stage, copy, swap, [*SECOND_REFUND_QUEUED, "ETH payments"])
        stage.networks["ETH"].forced_states[str((await stage.tx_hashes())[-1])] = state
        eth.calls.clear()
        await stage.finish(copy)

    assert (eth.calls.count("sign"), eth.calls.count("broadcast")) == (0, 0)
    assert await stage.status(swap) == "completed"
    assert len(await stage.tx_hashes()) == 2


async def test_a_further_refund_that_cannot_be_signed_changes_nothing_and_holds_nobody_back(stage: Stage, eth: InterferingNetwork) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)

        async def refuse() -> None:
            message = "the network refuses it"
            raise RejectedError(message)

        eth.before["sign"] = refuse

        async with stage.copy(ETH=eth) as refusing:
            await stage.finish(refusing)

        assert (await stage.status(swap), stage.refunded(swap)) == ("completed", [])
        other = await finished(stage, copy)

    assert await stage.status(other) == "completed"


@pytest.mark.parametrize("finish", ["completed", "refunded"])
@pytest.mark.parametrize("waited", [0, WINDOW - 1, WINDOW])
async def test_a_finished_swap_is_watched_for_6_more_hours(stage: Stage, finish: str, waited: float) -> None:
    async with stage.copy() as copy:
        swap = await finished(stage, copy, finish)
        end = await stage.status(swap)
        sent = len(await stage.tx_hashes())
        stage.clock.advance(waited)
        await copy.find_deposits()
        stage.deposit(swap, "0.3")
        await stage.finish(copy)

    assert (await stage.status(swap), len(await stage.tx_hashes())) == (end, sent + 1)
    assert "0.2999" in stage.refunded(swap)


@pytest.mark.parametrize("finish", ["completed", "refunded"])
async def test_a_deposit_more_than_6_hours_after_the_end_is_left_alone(stage: Stage, finish: str) -> None:
    async with stage.copy() as copy:
        swap = await finished(stage, copy, finish)
        returned = stage.refunded(swap)
        stage.clock.advance(AFTER_THE_WATCH)
        await copy.find_deposits()
        stage.deposit(swap, "0.3")
        await stage.finish(copy, passes=6)

    assert (held(stage, swap), stage.refunded(swap)) == (Decimal("0.3"), returned)
    assert await stage.column("SELECT count(*) FROM deposits") == [1]


async def test_a_deposit_within_the_6_hours_seen_after_a_long_break_goes_back(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await finished(stage, copy)
        stage.clock.advance(3600)
        stage.deposit(swap, "0.3")
        stage.clock.advance(86400)
        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_the_watching_ends_only_after_a_read_that_started_past_the_6_hours(stage: Stage, eth: InterferingNetwork) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await finished(stage, copy)
        stage.clock.advance(86400)
        eth.before["find_deposits"] = provider_down

        with pytest.raises(ConnectionError):
            await copy.find_deposits()

        stage.deposit(swap, "0.3")
        eth.before.clear()
        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_a_deposit_made_while_the_last_read_of_the_window_is_answered_goes_back(stage: Stage, eth: InterferingNetwork) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await finished(stage, copy)
        stage.clock.advance(WINDOW - 1)

        async def pay_while_the_answer_is_on_its_way() -> None:
            eth.after.clear()
            stage.deposit(swap, "0.3")
            stage.clock.advance(3)

        eth.after["find_deposits"] = pay_while_the_answer_is_on_its_way
        await copy.find_deposits()
        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_the_first_read_after_the_migration_already_watches_the_finished_swaps(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)

        async with session(stage.database_url) as migration:
            await migration.execute("UPDATE swaps SET watch_until = NULL")
            await migration.execute("UPDATE chain_state SET read_through = NULL")

        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_a_failed_swap_is_not_watched_and_sends_nothing_more(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        stage.deposit(swap, "0.0001")
        await stage.finish(copy)
        stage.deposit(swap, "0.3")
        await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap)) == ("failed", [])
    assert await stage.column("SELECT count(*) FROM deposits") == [1]


async def test_a_refund_that_waits_when_its_swap_fails_is_never_signed(stage: Stage, eth: InterferingNetwork) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await swap_at(stage, copy, [*PAYING_OUT, *SECOND_REFUND_QUEUED])
        await fail_every_swap(stage)
        eth.calls.clear()
        await stage.finish(copy)

    assert (eth.calls.count("sign"), stage.refunded(swap)) == (0, [])


async def test_a_swap_that_fails_while_its_further_refund_is_being_signed_sends_nothing(stage: Stage, eth: InterferingNetwork) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await finished(stage, copy)
        await advance_to(stage, copy, swap, SECOND_REFUND_QUEUED)
        eth.after["sign"] = partial(fail_every_swap, stage)
        await copy.pay_out("ETH")

    assert (eth.calls.count("sign"), stage.refunded(swap), len(await stage.tx_hashes())) == (1, [], 1)


async def test_a_swap_that_fails_while_its_further_deposit_is_checked_queues_no_refund(stage: Stage, eth: InterferingNetwork) -> None:
    async with stage.copy(ETH=eth) as copy:
        swap = await swap_at(stage, copy, PAYING_OUT)
        stage.deposit(swap, "0.3")
        stage.networks["ETH"].mine(6)
        eth.after["deposit_state"] = partial(fail_every_swap, stage)
        await copy.find_deposits()

    assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("failed", ["payout queued"])


@pytest.mark.parametrize(
    ("amount", "answer", "line"),
    [
        ("0.3", TxKind.CONFIRMED, "refund_confirmed 6 6"),
        ("0.3", TxKind.DEAD, "error refund payment_failed"),
        ("0.0001", None, "error below_fee"),
    ],
    ids=["confirmed", "given up", "below the fee"],
)
async def test_the_end_of_a_further_refund_keeps_what_the_payout_changed_meanwhile(
    stage: Stage, amount: str, answer: TxKind | None, line: str
) -> None:
    async with stage.copy() as copy:
        swap = await swap_at(stage, copy, PAYOUT_SENT)
        stage.deposit(swap, amount)
        await advance_to(stage, copy, swap, ["mine", "ETH deposits"])

        if answer is not None:
            await copy.pay_out("ETH")
            stage.networks["ETH"].forced_states[str((await stage.tx_hashes())[-1])] = TxState(answer, 6)

        async with session(stage.database_url) as other_copy:
            async with other_copy.transaction():
                await other_copy.execute("UPDATE swaps SET status = 'completed' WHERE id = $1", swap["id"])
                ending = asyncio.create_task(copy.pay_out("ETH"))
                await wait_until_blocked(other_copy, ending)

            await ending

    assert (await stage.status(swap), (await stage.log(swap))[-1]) == ("completed", line)


async def test_the_page_shows_the_payout_although_a_further_refund_was_queued_before_it(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        main = stage.deposit(swap)
        stage.networks["ETH"].forced_states[main] = TxState(TxKind.PENDING, 2)
        await copy.find_deposits()
        stage.deposit(swap, "0.3")
        await stage.finish(copy)
        body = await stage.read(swap)
        assert (body["status"], body["refund"], body["confirmations"]) == ("confirming", None, {"count": 2, "required": 6})

        del stage.networks["ETH"].forced_states[main]
        await stage.finish(copy)

    assert await stage.column(PAYMENTS) == ["refund confirmed", "payout confirmed"]
    body = await stage.read(swap)
    assert (body["status"], body["received_amount"], body["refund"]) == ("completed", "0.01", None)


@pytest.mark.parametrize("table", ["chain_state", "deposits", "events", "payments", "payment_txs"])
async def test_a_crash_while_saving_a_further_refund_loses_and_doubles_nothing(stage: Stage, table: str) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)
        await stage.work_through_crashes(copy, table)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_a_crash_around_any_network_call_never_returns_a_further_deposit_twice(stage: Stage, crashing_network: InterferingNetwork) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)

    await stage.crash_and_restart(crashing_network)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_two_copies_return_a_further_deposit_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)

    networks = two_meeting_networks(stage.networks["ETH"])

    await stage.work_in_two_copies(networks)

    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    await assert_paid_and_the_rest_returned(stage, swap)
    assert [line for line in await stage.log(swap) if line in FURTHER_STORY] == FURTHER_STORY


async def test_stamping_the_watch_deadlines_never_deadlocks_with_the_read_of_another_copy(stage: Stage) -> None:
    async with stage.copy() as copy:
        await finished(stage, copy)
        await finished(stage, copy)

        async with session(stage.database_url) as other_copy:
            await other_copy.execute("UPDATE swaps SET watch_until = NULL")
            first, second = await stage.column("SELECT id FROM swaps ORDER BY ctid")
            lock_the_swap = "SELECT 1 FROM swaps WHERE id = $1 FOR UPDATE"

            async with other_copy.transaction():
                await other_copy.execute("SELECT 1 FROM chain_state WHERE asset = 'ETH' FOR UPDATE")
                await other_copy.execute(lock_the_swap, second)
                reading = asyncio.create_task(copy.find_deposits())
                await wait_until_blocked(other_copy, reading)
                await other_copy.execute(lock_the_swap, first)

            await reading

    assert await stage.column("SELECT count(*) FROM swaps WHERE watch_until IS NULL") == [0]


async def move_the_cursor_of_an_older_copy_to_the_newest_block(stage: Stage) -> None:
    newest = (await stage.networks["ETH"].find_deposits(unpaid(), None)).cursor

    async with session(stage.database_url) as older_copy:
        await older_copy.execute("UPDATE chain_state SET cursor = $1 WHERE asset = 'ETH'", newest)


async def test_a_deposit_an_older_copy_read_past_without_watching_it_is_still_returned(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, _ = await deposit_again(stage, copy)
        await move_the_cursor_of_an_older_copy_to_the_newest_block(stage)
        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


async def test_a_further_deposit_an_older_copy_only_noted_is_returned(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, tx_hash = await deposit_again(stage, copy)
        await stage.note_deposit_as_an_older_copy(swap, tx_hash, "0.3", is_main=False)
        await move_the_cursor_of_an_older_copy_to_the_newest_block(stage)
        await stage.finish(copy)

    await assert_paid_and_the_rest_returned(stage, swap)


REFUND_WITHOUT = "INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status) SELECT 'refund', {}"


@pytest.mark.parametrize(
    "statement",
    [
        REFUND_WITHOUT.format("id, NULL, 'ETH', 'x', 1, 'queued' FROM swaps"),
        REFUND_WITHOUT.format("NULL, id, 'ETH', 'x', 1, 'queued' FROM deposits"),
        "UPDATE payments SET deposit_id = NULL WHERE kind = 'refund'",
        "UPDATE payments SET swap_id = NULL WHERE kind = 'refund'",
        "UPDATE payments SET kind = 'refund', deposit_id = NULL",
    ],
)
async def test_the_database_refuses_a_refund_without_its_swap_or_deposit(stage: Stage, statement: str) -> None:
    async with stage.copy() as copy:
        await finished(stage, copy, "refunded")

    async with session(stage.database_url) as owner:
        with pytest.raises(asyncpg.CheckViolationError, match="a_refund_has_its_swap_and_deposit"):
            await owner.execute(statement)
