import asyncio
import logging
from decimal import Decimal
from itertools import count
from typing import TYPE_CHECKING

import pytest
from database_session import session
from failing_payments import force
from interfering_network import InterferingNetwork, meeting, provider_down, two_meeting_networks
from partial_reads import limit_reads
from stage import staged
from stopping_at_a_step import is_stopped_at
from together import together
from vanishing_deposits import (
    DAY,
    FIRST,
    GONE,
    PAYMENTS,
    assert_paid_out_and_nothing_returned,
    detected,
    lose_the_first_and_pay_again,
    lost,
    wait_until_gone,
)

from cambista.chains.base import TxKind, TxState
from cambista.config import Config

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

STAGES = 4
DEADLINE = Config.deposit_window_seconds
PAID = ["deposit_confirmed 6 6", "rate_set 0.194 SOL", "payout_sent", "confirmations 0 payout 1", "payout_confirmed 1 1", "swap_completed"]
REFUNDED = ["deposit_confirmed 6 6", "refund_sent", "confirmations 0 refund 6", "refund_confirmed 6 6"]
MAIN = "SELECT is_main FROM deposits ORDER BY id"


@pytest.fixture
async def copy(stage: Stage, eth: InterferingNetwork) -> AsyncIterator[Copy]:
    async with stage.copy(ETH=eth) as running:
        yield running


@pytest.fixture
async def swap(stage: Stage) -> dict[str, str]:
    return await stage.create()


async def replaced(stage: Stage, copy: Copy, amounts: tuple[str, str] = ("0.01", "0.01")) -> tuple[dict[str, str], str, str]:
    swap = await stage.create()

    return swap, await lost(stage, copy, swap, amounts[0]), await detected(stage, copy, swap, amounts[1])


async def doubted_beside_another(stage: Stage, copy: Copy, swap: dict[str, str]) -> str:
    first = await detected(stage, copy, swap)
    force(stage, first, TxKind.UNKNOWN)
    stage.deposit(swap)

    return first


async def followed_by_another(stage: Stage, copy: Copy, swap: dict[str, str], blocks: int) -> str:
    first = await detected(stage, copy, swap)
    force(stage, first, TxKind.PENDING)
    stage.deposit(swap)
    stage.networks["ETH"].mine(blocks)
    await copy.find_deposits()

    return first


async def assert_paid_once_and_the_old_deposit_returned(stage: Stage, swap: dict[str, str]) -> None:
    assert await stage.column("SELECT kind || ' ' || status FROM payments ORDER BY kind") == ["payout confirmed", "refund confirmed"]
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.0099"])
    assert len(await stage.tx_hashes()) == 2


@pytest.mark.parametrize(("amount", "status"), [("0.01", "confirming"), ("0.5", "refunding")])
async def test_a_deposit_that_disappears_changes_nothing_and_can_still_come_back(
    stage: Stage, copy: Copy, swap: dict[str, str], amount: str, status: str
) -> None:
    tx_hash = await lost(stage, copy, swap, amount)
    before = await stage.read(swap), await stage.log(swap)
    await stage.finish(copy)
    assert (await stage.read(swap), await stage.log(swap)) == before
    assert (await stage.status(swap), await stage.column(PAYMENTS)) == (status, [])

    stage.networks["ETH"].bring_back(tx_hash)
    await stage.finish(copy)

    assert len(await stage.tx_hashes()) == 1
    assert (stage.paid_out(swap), stage.refunded(swap)) == ((["0.194"], []) if status == "confirming" else ([], ["0.4999"]))


@pytest.mark.parametrize("gone", [TxKind.UNKNOWN, TxKind.DEAD])
@pytest.mark.parametrize(
    ("amounts", "paid_out", "refunded"),
    [
        (("0.01", "0.01"), ["0.194"], []),
        (("0.01", "0.0102"), ["0.19788"], []),
        (("0.5", "0.0098"), ["0.19012"], []),
        (("0.01", "0.5"), [], ["0.4999"]),
        (("0.5", "0.3"), [], ["0.2999"]),
    ],
)
async def test_the_next_deposit_takes_the_place_of_a_lost_one_and_its_amount_decides(
    stage: Stage, gone: TxKind, amounts: tuple[str, str], paid_out: list[str], refunded: list[str]
) -> None:
    refund = {"received_amount": amounts[1], "sent_amount": None}
    shown = ("confirming", None, None) if paid_out else ("refunding", "wrong_amount", refund)

    async with stage.copy() as copy:
        swap = await stage.create()
        force(stage, await lost(stage, copy, swap, amounts[0]), gone)
        await detected(stage, copy, swap, amounts[1])
        body = await stage.read(swap)
        assert (body["status"], body["reason"], body["refund"]) == shown
        assert await stage.column(MAIN) == [False, True]

        await stage.finish(copy)

    assert await stage.status(swap) == ("completed" if paid_out else "refunded")
    assert (stage.paid_out(swap), stage.refunded(swap), len(await stage.tx_hashes())) == (paid_out, refunded, 1)


@pytest.mark.parametrize(
    ("second", "story"),
    [
        ("0.01", ["deposit_detected 0.01 ETH", "confirmations 0 deposit 6", *PAID]),
        ("0.5", ["deposit_detected 0.5 ETH", "amount_outside_tolerance", "confirmations 0 deposit 6", *REFUNDED]),
    ],
)
async def test_the_console_tells_about_both_deposits(stage: Stage, copy: Copy, second: str, story: list[str]) -> None:
    swap, _, _ = await replaced(stage, copy, ("0.01", second))
    await stage.finish(copy)

    assert await stage.log(swap) == [*FIRST, *story]


@pytest.mark.parametrize("other", ["0.00005", "0.3", "0.01"])
async def test_one_unknown_from_a_lagging_node_gives_the_place_to_no_other_deposit(
    stage: Stage, copy: Copy, swap: dict[str, str], other: str
) -> None:
    first = stage.deposit(swap)
    stage.deposit(swap, other)
    stage.networks["ETH"].mine(6)
    force(stage, first, TxKind.UNKNOWN)
    await copy.find_deposits()
    assert (await stage.status(swap), await stage.column(MAIN), await stage.column(PAYMENTS)) == ("confirming", [True, False], [])

    stage.networks["ETH"].forced_states.clear()
    await stage.finish(copy, passes=6)

    returned = [] if other == "0.00005" else [str(Decimal(other) - Decimal("0.0001"))]
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], returned)


async def test_the_place_is_handed_over_exactly_when_the_deposit_was_unknown_for_the_whole_time(stage: Stage) -> None:
    for wait, places in ((GONE - 1, [True, False]), (GONE, [False, True])):
        swap = await stage.create()

        async with stage.copy() as copy:
            await doubted_beside_another(stage, copy, swap)
            await copy.find_deposits()

        stage.clock.advance(wait)

        async with stage.copy() as restarted:
            await restarted.find_deposits()

        assert (await stage.column("SELECT is_main FROM deposits ORDER BY id"))[-2:] == places


async def test_a_dead_deposit_is_replaced_at_once(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    force(stage, await detected(stage, copy, swap), TxKind.DEAD)
    await detected(stage, copy, swap)

    assert await stage.column(MAIN) == [False, True]


async def test_many_passes_in_the_same_moment_are_not_enough(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await doubted_beside_another(stage, copy, swap)

    for _ in range(5):
        await copy.find_deposits()

    assert await stage.column(MAIN) == [True, False]


@pytest.mark.parametrize("by_an_older_copy", [False, True])
async def test_any_other_answer_about_the_deposit_starts_the_time_again(
    stage: Stage, copy: Copy, swap: dict[str, str], *, by_an_older_copy: bool
) -> None:
    first = await doubted_beside_another(stage, copy, swap)
    await copy.find_deposits()
    stage.clock.advance(GONE - 1)

    if by_an_older_copy:
        async with session(stage.database_url) as older_copy:
            await older_copy.execute("UPDATE deposits SET state = 'pending' WHERE is_main")
    else:
        force(stage, first, TxKind.PENDING)
        await copy.find_deposits()
        force(stage, first, TxKind.UNKNOWN)

    stage.clock.advance(1)
    await copy.find_deposits()
    stage.clock.advance(GONE - 1)
    await copy.find_deposits()
    assert await stage.column(MAIN) == [True, False]

    stage.clock.advance(1)
    await copy.find_deposits()
    assert await stage.column(MAIN) == [False, True]


async def test_the_time_starts_after_the_answer_and_ends_before_the_next_one(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork
) -> None:
    async def answer_slowly() -> None:
        stage.clock.advance(GONE)

    await doubted_beside_another(stage, copy, swap)
    eth.after["deposit_state"] = answer_slowly
    await copy.find_deposits()
    eth.after.clear()
    await copy.find_deposits()
    assert await stage.column(MAIN) == [True, False]


async def test_an_answer_of_the_other_copy_starts_the_time_again(stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork) -> None:
    first = await doubted_beside_another(stage, copy, swap)
    await copy.find_deposits()
    stage.clock.advance(GONE)

    async with stage.copy() as other:

        async def let_the_other_copy_see_it() -> None:
            eth.after.clear()
            force(stage, first, TxKind.PENDING)
            await other.find_deposits()

        eth.after["deposit_state"] = let_the_other_copy_see_it
        await copy.find_deposits()

    assert await stage.column(MAIN) == [True, False]


async def test_the_first_of_the_later_deposits_takes_the_place(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)

    for amount in ("0.0102", "0.01", "0.3"):
        stage.deposit(swap, amount)

    await stage.finish(copy, passes=8)

    assert await stage.column(MAIN) == [False, True, False, False]
    assert (stage.paid_out(swap), stage.refunded(swap)) == (["0.19788"], ["0.0099", "0.2999"])


async def test_the_confirmations_are_counted_from_zero_for_the_new_deposit(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = stage.deposit(swap)
    stage.networks["ETH"].mine(4)
    await copy.find_deposits()
    stage.networks["ETH"].forget(first)
    await wait_until_gone(stage, copy)
    assert (await stage.read(swap))["confirmations"] == {"count": 4, "required": 6}

    await detected(stage, copy, swap)
    assert (await stage.read(swap))["confirmations"] == {"count": 0, "required": 6}

    stage.networks["ETH"].mine(2)
    await copy.find_deposits()

    assert (await stage.log(swap))[-2:] == ["confirmations 0 deposit 6", "confirmations 2 deposit 6"]


async def test_a_deposit_that_was_counted_as_a_further_one_tells_its_confirmations_again(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await followed_by_another(stage, copy, swap, 2)
    force(stage, first, TxKind.UNKNOWN)
    await wait_until_gone(stage, copy)
    await copy.find_deposits()

    assert (await stage.log(swap))[-2:] == ["confirmations 0 deposit 6", "confirmations 2 deposit 6"]


async def test_a_deposit_that_replaces_a_late_one_is_late_too(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    stage.clock.advance(DEADLINE)
    await copy.find_deposits()
    await lost(stage, copy, swap)
    await detected(stage, copy, swap)
    assert (await stage.log(swap))[-3:] == ["deposit_detected 0.01 ETH", "late_deposit", "confirmations 0 deposit 6"]

    await stage.finish(copy)

    assert ((await stage.read(swap))["reason"], stage.refunded(swap), stage.paid_out(swap)) == ("late_deposit", ["0.0099"], [])


@pytest.mark.parametrize(("rate_type", "paid_out"), [("floating", "0.097"), ("fixed", "0.192")])
async def test_a_replacement_after_the_deposit_deadline_is_on_time_because_the_swap_never_expired(
    stage: Stage, copy: Copy, rate_type: str, paid_out: str
) -> None:
    swap = await stage.create(rate_type=rate_type)
    await lost(stage, copy, swap)
    stage.clock.advance(DEADLINE + 3600)
    await copy.find_deposits()
    await stage.set_price("ETH", "800")
    await detected(stage, copy, swap)
    await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", [paid_out], [])


@pytest.mark.parametrize("passes", [0, 1, 2, 5], ids=["before it is confirmed", "paying out", "payout sent", "completed"])
async def test_an_old_deposit_that_comes_back_after_its_replacement_is_returned(stage: Stage, copy: Copy, passes: int) -> None:
    swap, old, _ = await replaced(stage, copy)
    stage.networks["ETH"].mine(6 if passes else 0)

    for _ in range(passes):
        await copy.work()
        stage.networks["SOL"].mine()

    stage.networks["ETH"].bring_back(old)
    await stage.finish(copy)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)
    assert await stage.column(MAIN) == [False, True]


@pytest.mark.parametrize("passes", [0, 1, 2, 5], ids=["before it is confirmed", "refund queued", "refund sent", "refunded"])
async def test_an_old_deposit_that_comes_back_around_a_refund_waits_for_it_and_is_returned_too(stage: Stage, copy: Copy, passes: int) -> None:
    swap, old, _ = await replaced(stage, copy, ("0.01", "0.5"))
    stage.networks["ETH"].mine(6 if passes else 0)

    for _ in range(passes):
        await copy.work()
        stage.networks["ETH"].mine(3)

    stage.networks["ETH"].bring_back(old)
    await stage.finish(copy, passes=6)

    assert (await stage.status(swap), stage.refunded(swap), stage.paid_out(swap)) == ("refunded", ["0.4999", "0.0099"], [])
    assert stage.networks["ETH"].held(swap["deposit_address"]) == 0


async def test_an_old_deposit_that_comes_back_together_with_the_new_one_keeps_its_place(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    old = await lost(stage, copy, swap)
    await copy.find_deposits()
    stage.networks["ETH"].bring_back(old)
    stage.deposit(swap, "0.3")
    await stage.finish(copy)

    assert await stage.column(MAIN) == [True, False]
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.2999"])


@pytest.mark.parametrize("answer", [TxState(TxKind.PENDING), TxState(TxKind.PENDING, 5), TxState(TxKind.REVERTED, 6)])
async def test_a_deposit_the_network_still_knows_is_never_replaced(stage: Stage, copy: Copy, swap: dict[str, str], answer: TxState) -> None:
    first = await detected(stage, copy, swap)
    force(stage, first, answer.kind, answer.confirmations)
    await detected(stage, copy, swap, "0.3")
    await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("confirming", [], ["0.2999"])
    assert await stage.column(MAIN) == [True, False]


@pytest.mark.parametrize("first", ["0.01", "0.5"])
async def test_a_deposit_that_was_already_there_when_the_first_one_disappeared_takes_its_place(
    stage: Stage, copy: Copy, swap: dict[str, str], first: str
) -> None:
    old = await detected(stage, copy, swap, first)
    await detected(stage, copy, swap)
    assert await stage.column(MAIN) == [True, False]

    stage.networks["ETH"].forget(old)
    await wait_until_gone(stage, copy)
    await stage.finish(copy)

    await assert_paid_out_and_nothing_returned(stage, swap)


async def test_a_deposit_whose_refund_is_queued_never_becomes_a_payout_as_well(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await followed_by_another(stage, copy, swap, 6)
    assert await stage.column(PAYMENTS) == ["refund queued"]

    force(stage, first, TxKind.UNKNOWN)
    await wait_until_gone(stage, copy)
    await stage.finish(copy)
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("confirming", [], ["0.0099"])

    await detected(stage, copy, swap)
    await stage.finish(copy)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)
    assert await stage.column(MAIN) == [False, False, True]


async def test_a_queued_refund_of_a_further_deposit_waits_when_the_swap_turns_into_a_refund(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await detected(stage, copy, swap)
    force(stage, first, TxKind.PENDING)
    stage.deposit(swap, "0.3")
    stage.networks["ETH"].mine(6)
    await copy.find_deposits()
    force(stage, first, TxKind.UNKNOWN)
    await wait_until_gone(stage, copy)
    await detected(stage, copy, swap, "0.5")
    await copy.pay_out("ETH")
    assert (await stage.status(swap), await stage.tx_hashes()) == ("refunding", [])

    await stage.finish(copy, passes=3)
    assert (await stage.status(swap), stage.refunded(swap)) == ("refunded", ["0.4999"])

    await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap)) == ("refunded", ["0.4999", "0.2999"])


async def test_a_deposit_that_disappears_again_and_again_is_replaced_every_time_and_every_one_that_returns_goes_back(
    stage: Stage, copy: Copy, swap: dict[str, str]
) -> None:
    gone = [await lost(stage, copy, swap) for _ in range(4)]
    await detected(stage, copy, swap)
    await stage.finish(copy)
    await assert_paid_out_and_nothing_returned(stage, swap)

    for tx_hash in gone:
        stage.networks["ETH"].bring_back(tx_hash)

    await stage.finish(copy, passes=8)

    assert await stage.column(MAIN) == [False] * 4 + [True]
    assert (stage.paid_out(swap), stage.refunded(swap)) == (["0.194"], ["0.0099"] * 4)


@pytest.mark.parametrize(("second", "status"), [("0.01", "confirming"), ("0.5", "refunding")])
async def test_when_the_replacement_is_gone_the_old_deposit_finishes_the_swap_only_once_it_is_confirmed(
    stage: Stage, copy: Copy, second: str, status: str
) -> None:
    swap, old, new = await replaced(stage, copy, ("0.01", second))
    stage.networks["ETH"].forget(new)
    stage.networks["ETH"].bring_back(old)
    before = await stage.log(swap)
    await wait_until_gone(stage, copy)
    stage.networks["ETH"].mine(5)
    await copy.find_deposits()
    assert (await stage.status(swap), await stage.log(swap), await stage.column(MAIN)) == (status, before, [False, True])

    await stage.finish(copy)
    assert await stage.column(MAIN) == [True, False]

    stage.networks["ETH"].bring_back(new)
    await stage.finish(copy)

    returned = str(Decimal(second) - Decimal("0.0001"))
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], [returned])


async def test_the_next_deposit_goes_before_an_old_one_that_came_back(stage: Stage, copy: Copy) -> None:
    swap, old, second = await replaced(stage, copy, ("0.0099", "0.01"))
    stage.networks["ETH"].forget(second)
    await wait_until_gone(stage, copy)
    stage.networks["ETH"].bring_back(old)
    stage.deposit(swap)
    stage.networks["ETH"].mine(6)
    await stage.finish(copy)

    assert await stage.column(MAIN) == [False, False, True]
    assert (stage.paid_out(swap), stage.refunded(swap)) == (["0.194"], ["0.0098"])


async def test_a_deposit_wrongly_reported_as_gone_is_returned_and_the_new_one_paid_out(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await detected(stage, copy, swap)
    force(stage, first, TxKind.UNKNOWN)
    await wait_until_gone(stage, copy)
    await detected(stage, copy, swap)
    del stage.networks["ETH"].forced_states[first]
    await stage.finish(copy)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)


async def test_a_node_that_knows_neither_deposit_replaces_nothing(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    first = await detected(stage, copy, swap)
    second = stage.deposit(swap, "0.3")
    force(stage, first, TxKind.UNKNOWN)
    force(stage, second, TxKind.UNKNOWN)
    await copy.find_deposits()
    assert await stage.column(MAIN) == [True, False]

    stage.networks["ETH"].forced_states.clear()
    await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.2999"])


async def test_a_partial_read_replaces_only_a_deposit_that_is_really_gone(stage: Stage, copy: Copy) -> None:
    there, gone = await stage.create(), await stage.create()
    await detected(stage, copy, there)
    await lost(stage, copy, gone)
    limit_reads(stage, 1)
    stage.deposit(there, "0.3")
    stage.deposit(gone, "0.3")
    stage.networks["ETH"].pay("memory-eth-someone-else", Decimal(1))

    for _ in range(2):
        await copy.find_deposits()

    assert [await stage.status(swap) for swap in (there, gone)] == ["confirming", "refunding"]


async def test_a_further_deposit_waits_while_the_network_does_not_answer_about_the_first_one(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork
) -> None:
    first = await lost(stage, copy, swap)
    stage.deposit(swap)
    stage.networks["ETH"].mine(6)

    async def fail_about_the_first_one() -> None:
        eth.before.clear()
        await provider_down()

    eth.before["deposit_state"] = fail_about_the_first_one
    await copy.find_deposits()
    assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("confirming", [])

    await stage.finish(copy)
    stage.networks["ETH"].bring_back(first)
    await stage.finish(copy)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)


async def test_a_crash_between_noting_the_new_deposit_and_handing_over_the_place_loses_nothing(
    stage: Stage, copy: Copy, eth: InterferingNetwork
) -> None:
    swap, _ = await lose_the_first_and_pay_again(stage, copy)
    eth.before["deposit_state"] = provider_down
    await copy.find_deposits()
    assert (await stage.column(MAIN), await stage.status(swap)) == ([True, False], "confirming")

    eth.before.clear()
    await stage.finish(copy)

    await assert_paid_out_and_nothing_returned(stage, swap)


@pytest.mark.parametrize("table", ["chain_state", "deposits", "swaps", "events", "payments", "payment_txs"])
async def test_a_crash_while_saving_a_replacement_leaves_nothing_half_done(stage: Stage, copy: Copy, table: str) -> None:
    swap, old = await lose_the_first_and_pay_again(stage, copy)
    await stage.work_through_crashes(copy, table)
    stage.networks["ETH"].bring_back(old)
    await stage.finish(copy, passes=6)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)
    assert (await stage.log(swap))[: len(FIRST) + 3] == [*FIRST, *FIRST[2:], PAID[0]]


async def test_a_crash_around_any_network_call_never_pays_for_a_replaced_deposit_twice(
    stage: Stage, copy: Copy, crashing_network: InterferingNetwork
) -> None:
    swap, old = await lose_the_first_and_pay_again(stage, copy)
    await copy.find_deposits()

    stage.networks["ETH"].bring_back(old)
    await stage.crash_and_restart(crashing_network)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)


async def replace_and_return(copy: Copy, stage: Stage, old: str) -> None:
    await copy.find_deposits()
    stage.networks["ETH"].bring_back(old)
    stage.networks["ETH"].mine(6)

    for _ in range(2):
        await copy.work()
        stage.networks["ETH"].mine(6)
        stage.networks["SOL"].mine()


async def test_a_new_copy_finishes_a_replacement_whose_copy_was_stopped_at_any_step(new_database: Callable[[], Awaitable[str]]) -> None:
    left_in: set[object] = set()

    async def stop_at_every_step(database_url: str, first: int) -> None:
        async with staged(database_url) as stage, stage.copy() as old_copy, stage.copy() as new_copy:
            await old_copy.work()

            for number, step in enumerate(count(first, STAGES), start=1):
                stage.clock.advance(DAY)
                swap, old = await lose_the_first_and_pay_again(stage, new_copy)
                is_stopped = await is_stopped_at(replace_and_return(old_copy, stage, old), step)
                left_in.add(await stage.status(swap))

                if old not in stage.networks["ETH"].received(swap["deposit_address"]):
                    stage.networks["ETH"].bring_back(old)

                await stage.finish(new_copy, passes=6)
                sent = len(stage.paid_out(swap)), len(stage.refunded(swap)), len(await stage.tx_hashes())
                assert (await stage.status(swap), sent) == ("completed", (number, number, 2 * number)), f"stopped at step {step}"

                if not is_stopped:
                    return

    cases = {f"every step from {first} by {STAGES}": stop_at_every_step(await new_database(), first) for first in range(1, STAGES + 1)}
    await together(cases)
    assert left_in == {"confirming", "paying_out", "completed"}


async def test_two_copies_replace_a_deposit_once_and_pay_for_each_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    async with stage.copy() as copy:
        swap, old = await lose_the_first_and_pay_again(stage, copy)

    networks = two_meeting_networks(stage.networks["ETH"])

    async with stage.copy(ETH=networks[0]) as one, stage.copy(ETH=networks[1]) as other:
        await asyncio.gather(one.find_deposits(), other.find_deposits())

    assert await stage.log(swap) == [*FIRST, *FIRST[2:]]
    stage.networks["ETH"].bring_back(old)
    await stage.work_in_two_copies(networks)

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    await assert_paid_once_and_the_old_deposit_returned(stage, swap)


async def test_two_copies_that_disagree_about_the_first_deposit_pay_for_each_deposit_once(stage: Stage) -> None:
    networks = [InterferingNetwork(stage.networks["ETH"]) for _ in range(2)]
    networks[0].after["find_deposits"] = networks[1].after["find_deposits"] = meeting(2)
    turns = count()

    async with stage.copy() as copy:
        swap = await stage.create()
        first = await detected(stage, copy, swap)
        force(stage, first, TxKind.UNKNOWN)
        stage.deposit(swap)
        stage.networks["ETH"].mine(6)
        await wait_until_gone(stage, copy)

    async def answer_differently_each_time() -> None:
        force(stage, first, TxKind.PENDING if next(turns) % 2 else TxKind.UNKNOWN)

    networks[0].before["deposit_state"] = networks[1].before["deposit_state"] = answer_differently_each_time

    async with stage.copy(ETH=networks[0]) as one, stage.copy(ETH=networks[1]) as other:
        for _ in range(3):
            await asyncio.gather(one.find_deposits(), other.find_deposits())

    stage.networks["ETH"].forced_states.clear()

    async with stage.copy() as copy:
        await stage.finish(copy, passes=6)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)


async def test_a_deposit_replaced_by_another_copy_after_it_was_asked_about_is_not_settled_from_the_old_answer(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: InterferingNetwork
) -> None:
    first = await detected(stage, copy, swap)

    async with stage.copy() as other:

        async def let_the_other_copy_replace_it() -> None:
            eth.after.clear()
            force(stage, first, TxKind.UNKNOWN)
            await wait_until_gone(stage, other)
            await detected(stage, other, swap)

        stage.networks["ETH"].mine(6)
        eth.after["deposit_state"] = let_the_other_copy_replace_it
        await copy.find_deposits()

    assert (await stage.status(swap), await stage.column(MAIN), await stage.column(PAYMENTS)) == ("confirming", [False, True], [])

    stage.networks["ETH"].forced_states.clear()
    await stage.finish(copy)

    await assert_paid_once_and_the_old_deposit_returned(stage, swap)


async def test_a_deposit_an_older_copy_noted_as_a_further_one_takes_the_place_of_the_lost_one(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)
    tx_hash = stage.deposit(swap)
    await stage.note_deposit_as_an_older_copy(swap, tx_hash, "0.01", is_main=False)
    await stage.finish(copy)

    await assert_paid_out_and_nothing_returned(stage, swap)


async def test_a_swap_that_ended_while_its_deposits_were_asked_about_is_left_alone(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    async def fail_the_swap() -> None:
        async with session(stage.database_url) as owner:
            await owner.execute("UPDATE swaps SET status = 'failed'")

    swap, _ = await lose_the_first_and_pay_again(stage, copy)
    stage.networks["ETH"].mine(6)
    eth.after["deposit_state"] = fail_the_swap
    await copy.find_deposits()

    assert (await stage.status(swap), await stage.column(MAIN), await stage.column(PAYMENTS)) == ("failed", [True, False], [])
