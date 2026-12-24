import asyncio
import logging
from typing import TYPE_CHECKING

import pytest
from failing_payments import (
    HOUR,
    MINUTE,
    OTHER_ETH,
    PAYOUT,
    REFUND,
    TO_OTHER_ETH,
    BreakingNetwork,
    assert_paid_out_once,
    breaking,
    failing,
    force,
    get_stuck,
    let_time_pass,
    send,
)
from interfering_network import Crash, crash, meeting
from serving import health
from swapping import REFUND_ETH

from cambista.chains.base import ProviderUnavailableError, RejectedError, TxKind
from cambista.config import PAYMENT_LIMITS

if TYPE_CHECKING:
    from failing_payments import Direction
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

REFUSED = RejectedError("refused")
STUCK = (200, "DEGRADED: QUEUE_STUCK ETH")
STUCK_WITHIN_THE_HOUR = (200, "DEGRADED: QUEUE_STUCK ETH, SWAP_FAILED")
ONLY_THE_FAILED_SWAP = (200, "DEGRADED: SWAP_FAILED")
PAYMENTS = "SELECT payments.status || ' ' || payment_txs.state FROM payments JOIN payment_txs ON payment_id = payments.id ORDER BY payments.id"


async def failure(stage: Stage, swap: dict[str, str]) -> tuple[object, ...]:
    body = await stage.read(swap)

    return body["status"], body["reason"], (await stage.log(swap))[-1]


def failed(direction: Direction) -> tuple[object, ...]:
    return "failed", "payment_failed", f"error {direction.name} payment_failed"


async def assert_queue_moves_on(stage: Stage, copy: Copy, told: tuple[int, str]) -> None:
    await copy.pay_out("ETH")
    assert (len(await stage.tx_hashes()), await health(stage.client)) == (2, told)


@pytest.mark.parametrize("direction", [PAYOUT, REFUND], ids=str)
@pytest.mark.parametrize(("kind", "confirmations"), [(TxKind.DEAD, 0), (TxKind.REVERTED, 6)])
async def test_a_transaction_that_can_no_longer_go_through_fails_the_swap_at_once(
    stage: Stage, direction: Direction, kind: TxKind, confirmations: int
) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, direction)
        force(stage, tx_hash, kind, confirmations)
        await copy.pay_out("ETH")
        assert await failure(stage, swap) == failed(direction)

        await let_time_pass(stage, copy, 2 * HOUR)
        assert (network.sent, network.calls.count("sign")) == ([tx_hash], 1)
        assert await health(stage.client) == (200, "OK")

        next_one = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await stage.finish(copy)

    assert await stage.status(next_one) == "completed"


@pytest.mark.parametrize("direction", [PAYOUT, REFUND], ids=str)
@pytest.mark.parametrize("kind", [TxKind.PENDING, TxKind.UNKNOWN])
async def test_an_hour_without_a_block_fails_the_swap_and_nothing_more_is_sent(stage: Stage, direction: Direction, kind: TxKind) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, direction)
        force(stage, tx_hash, kind)
        await let_time_pass(stage, copy, HOUR)
        assert (await stage.status(swap), await health(stage.client)) == (direction.open_status, (200, "OK"))
        assert set(network.sent) == {tx_hash}

        sent = len(network.sent)
        await let_time_pass(stage, copy, 3 * HOUR)

    assert (await failure(stage, swap), await health(stage.client)) == (failed(direction), STUCK)
    assert (len(network.sent), network.calls.count("sign")) == (sent, 1)


@pytest.mark.parametrize("kind", [TxKind.PENDING, TxKind.UNKNOWN])
async def test_a_stuck_transaction_holds_the_queue_until_the_owner_replaces_it(stage: Stage, kind: TxKind) -> None:
    async with stage.copy() as copy:
        tx_hash = await get_stuck(stage, copy, PAYOUT)
        force(stage, tx_hash, kind)
        waiting = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await let_time_pass(stage, copy, 5 * HOUR)
        assert (await stage.status(waiting), len(await stage.tx_hashes()), await health(stage.client)) == ("paying_out", 1, STUCK)

        force(stage, tx_hash, TxKind.DEAD)
        await assert_queue_moves_on(stage, copy, (200, "OK"))

        await stage.finish(copy)

    assert await stage.status(waiting) == "completed"


@pytest.mark.parametrize("kind", [TxKind.PENDING, TxKind.UNKNOWN])
async def test_a_transaction_that_may_still_get_into_a_block_holds_the_queue_before_it_is_given_up(stage: Stage, kind: TxKind) -> None:
    async with stage.copy() as copy:
        swap, tx_hash = await send(stage, copy, PAYOUT)
        force(stage, tx_hash, kind)
        waiting = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await let_time_pass(stage, copy, 5 * MINUTE)
        assert (await stage.status(swap), await stage.status(waiting), len(await stage.tx_hashes())) == ("paying_out", "paying_out", 1)

        stage.networks["ETH"].forced_states.clear()
        await stage.finish(copy)

    assert (await stage.status(swap), await stage.status(waiting)) == ("completed", "completed")


async def test_the_queue_waits_when_the_network_does_not_say_what_happened_to_a_stuck_transaction(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        await get_stuck(stage, copy, PAYOUT)
        await stage.queue_payout(copy, **TO_OTHER_ETH)
        network.before["tx_state"] = failing(ProviderUnavailableError("no answer"))
        await copy.pay_out("ETH")

    assert len(await stage.tx_hashes()) == 1


async def test_a_refund_stuck_on_its_own_address_holds_back_no_payouts(stage: Stage) -> None:
    async with stage.copy() as copy:
        _, tx_hash = await send(stage, copy, REFUND)
        force(stage, tx_hash, TxKind.PENDING)
        await let_time_pass(stage, copy, HOUR + MINUTE)
        payout = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await stage.finish(copy)

    assert (await stage.status(payout), await health(stage.client)) == ("completed", STUCK_WITHIN_THE_HOUR)


async def test_a_transaction_that_goes_through_while_it_is_given_up_is_noticed_and_never_paid_again(
    stage: Stage, caplog: pytest.LogCaptureFixture
) -> None:
    network = BreakingNetwork(stage.networks["ETH"])

    async def mine() -> None:
        stage.networks["ETH"].mine(6)

    async with stage.copy(ETH=network) as copy:
        swap, _ = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR)
        network.after["tx_state"] = mine
        await let_time_pass(stage, copy, MINUTE)
        assert (await stage.column(PAYMENTS), await health(stage.client)) == (["failed pending"], STUCK_WITHIN_THE_HOUR)

        next_one = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await stage.finish(copy)

    assert await failure(stage, swap) == failed(PAYOUT)
    assert (await stage.column(PAYMENTS), await health(stage.client)) == (["failed confirmed", "confirmed confirmed"], ONLY_THE_FAILED_SWAP)
    assert (await stage.status(next_one), len(stage.networks["ETH"].received(REFUND_ETH))) == ("completed", 1)
    assert [record.message for record in caplog.records if "went through" in record.message] == [
        "The ETH payment 1 went through after it was given up, do not pay it again"
    ]


async def test_a_transaction_confirmed_at_the_last_moment_completes_the_swap(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, _ = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR)
        stage.networks["ETH"].mine(6)
        await let_time_pass(stage, copy, MINUTE)

    assert await stage.status(swap) == "completed"


async def test_a_given_up_transaction_that_got_into_a_block_lets_the_queue_move_on(stage: Stage) -> None:
    async with stage.copy() as copy:
        await get_stuck(stage, copy, PAYOUT)
        stage.networks["ETH"].mine()
        await stage.queue_payout(copy, **TO_OTHER_ETH)
        await assert_queue_moves_on(stage, copy, ONLY_THE_FAILED_SWAP)

        stage.networks["ETH"].mine(6)
        await copy.pay_out("ETH")

    assert await stage.column(PAYMENTS) == ["failed confirmed", "confirmed confirmed"]


@pytest.mark.parametrize("error", [ProviderUnavailableError("no answer"), TimeoutError()], ids=repr)
async def test_an_outage_of_several_hours_does_not_count_towards_the_hour(stage: Stage, error: Exception) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR // 2)
        network.go_down(error)
        await let_time_pass(stage, copy, 5 * HOUR)
        network.come_back()
        await let_time_pass(stage, copy, HOUR // 2)
        assert (await stage.status(swap), network.sent[-1]) == ("paying_out", tx_hash)

        await let_time_pass(stage, copy, 2 * MINUTE)

    assert await stage.status(swap) == "failed"


@pytest.mark.parametrize("moment", ["before", "after"])
async def test_a_service_that_was_off_for_hours_sends_the_saved_transaction_again_first(stage: Stage, moment: str) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    getattr(network, moment)["broadcast"] = crash

    async with stage.copy(ETH=network) as crashing:
        swap = await PAYOUT.queue(stage, crashing)

        with pytest.raises(Crash):
            await crashing.pay_out("ETH")

    stage.clock.advance(10 * HOUR)

    async with stage.copy() as restarted:
        await restarted.pay_out("ETH")
        stage.clock.advance(10 * HOUR)
        await restarted.pay_out("ETH")
        assert await stage.status(swap) == "paying_out"
        await stage.finish(restarted)

    await assert_paid_out_once(stage, swap)


async def test_a_transaction_in_a_block_is_not_given_up_for_missing_confirmations(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, tx_hash = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR // 2)
        stage.networks["ETH"].mine(3)
        await let_time_pass(stage, copy, 2 * HOUR)
        assert await stage.status(swap) == "paying_out"

        force(stage, tx_hash, TxKind.UNKNOWN)
        await let_time_pass(stage, copy, HOUR - MINUTE)
        assert await stage.status(swap) == "paying_out"

        await let_time_pass(stage, copy, MINUTE)

    assert (await stage.status(swap), await health(stage.client)) == ("failed", STUCK_WITHIN_THE_HOUR)


async def refuse_for(stage: Stage, copy: Copy, passes: int) -> None:
    await let_time_pass(stage, copy, passes, step=1)


async def test_a_transaction_the_network_keeps_refusing_fails_the_swap_and_is_not_sent_again(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])
    network.before["broadcast"] = failing(REFUSED)

    async with stage.copy(ETH=network) as copy:
        swap, _ = await send(stage, copy, PAYOUT)
        await refuse_for(stage, copy, PAYMENT_LIMITS.refusals - 1)
        assert await stage.status(swap) == "paying_out"

        await refuse_for(stage, copy, 1)
        assert await failure(stage, swap) == failed(PAYOUT)

        sent = len(network.sent)
        await refuse_for(stage, copy, 10)

    assert (len(network.sent), await health(stage.client)) == (sent, STUCK_WITHIN_THE_HOUR)


@pytest.mark.parametrize("direction", [PAYOUT, REFUND], ids=str)
async def test_a_payment_in_a_block_that_a_lagging_node_does_not_show_is_not_given_up_for_being_known(stage: Stage, direction: Direction) -> None:
    async with stage.copy() as copy:
        swap = await direction.queue(stage, copy)
        stage.networks["ETH"].fall_behind()
        await copy.pay_out("ETH")
        stage.networks["ETH"].mine(6)
        await refuse_for(stage, copy, 5 * PAYMENT_LIMITS.refusals)
        assert (await stage.status(swap), await stage.column(PAYMENTS)) == (direction.open_status, ["sent unknown"])

        stage.networks["ETH"].catch_up()
        await copy.pay_out("ETH")

    assert await stage.status(swap) == direction.happy_end
    assert len(stage.networks["ETH"].received(REFUND_ETH)) == 1


async def test_a_transaction_accepted_in_between_is_not_given_up_for_refusals(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, PAYOUT)
        force(stage, tx_hash, TxKind.UNKNOWN)

        for _ in range(3):
            network.before["broadcast"] = failing(REFUSED)
            await refuse_for(stage, copy, PAYMENT_LIMITS.refusals - 1)
            del network.before["broadcast"]
            stage.networks["ETH"].forget(tx_hash)
            await refuse_for(stage, copy, 1)

    assert await stage.status(swap) == "paying_out"


@pytest.mark.parametrize("seen", ["at the first question", "after the refusal"])
async def test_a_transaction_seen_waiting_starts_the_count_of_refusals_again(stage: Stage, seen: str) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, PAYOUT)

        async def refuse_and_let_it_be_seen() -> None:
            force(stage, tx_hash, TxKind.PENDING)
            raise REFUSED

        for _ in range(2):
            force(stage, tx_hash, TxKind.UNKNOWN)
            network.before["broadcast"] = failing(REFUSED)
            await refuse_for(stage, copy, PAYMENT_LIMITS.refusals - 1)

            if seen == "after the refusal":
                network.before["broadcast"] = refuse_and_let_it_be_seen
            else:
                force(stage, tx_hash, TxKind.PENDING)

            await refuse_for(stage, copy, 1)

    assert await stage.status(swap) == "paying_out"


async def test_refusing_a_transaction_the_network_knows_or_had_in_a_block_is_no_failure(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, PAYOUT)
        network.before["broadcast"] = failing(REFUSED)
        await refuse_for(stage, copy, 2 * PAYMENT_LIMITS.refusals)
        stage.networks["ETH"].mine()
        await refuse_for(stage, copy, 1)
        force(stage, tx_hash, TxKind.UNKNOWN)
        await refuse_for(stage, copy, 2 * PAYMENT_LIMITS.refusals)
        assert await stage.status(swap) == "paying_out"

        stage.networks["ETH"].forced_states.clear()
        await stage.finish(copy)

    await assert_paid_out_once(stage, swap)


@pytest.mark.parametrize("kind", [TxKind.PENDING, TxKind.DEAD])
async def test_two_copies_give_up_a_payment_once(stage: Stage, kind: TxKind, caplog: pytest.LogCaptureFixture) -> None:
    networks = [BreakingNetwork(stage.networks["ETH"]) for _ in range(2)]

    async with stage.copy(ETH=networks[0]) as old, stage.copy(ETH=networks[1]) as new:
        swap, tx_hash = await send(stage, old, PAYOUT)
        await let_time_pass(stage, old, HOUR)
        force(stage, tx_hash, kind)
        stage.clock.advance(MINUTE)
        networks[0].after["tx_state"] = networks[1].after["tx_state"] = meeting(2)
        sent = len(networks[0].sent)
        await asyncio.gather(old.pay_out("ETH"), new.pay_out("ETH"))

    assert (len(networks[0].sent), networks[1].sent) == (sent, [])
    assert [line for line in await stage.log(swap) if line.startswith("error")] == ["error payout payment_failed"]
    assert [record.message for record in caplog.records if record.levelno >= logging.ERROR] == [
        f"The ETH payment 1 failed because its transaction is {kind}, so nothing more is sent for it"
    ]


@pytest.mark.parametrize("states", [(TxKind.PENDING, TxKind.CONFIRMED), (TxKind.CONFIRMED, TxKind.PENDING)], ids=["confirms", "gives up"])
async def test_two_copies_that_disagree_at_the_deadline_leave_one_ending_and_one_transaction(stage: Stage, states: tuple[TxKind, TxKind]) -> None:
    network = BreakingNetwork(stage.networks["ETH"])

    async with stage.copy() as other, stage.copy(ETH=network) as copy:
        swap, tx_hash = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR)
        force(stage, tx_hash, states[0])
        stage.clock.advance(MINUTE)

        async def let_the_other_copy_see_something_else() -> None:
            network.after.clear()
            force(stage, tx_hash, states[1])
            await other.pay_out("ETH")

        network.after["tx_state"] = let_the_other_copy_see_something_else
        sent = len(network.sent)
        await copy.pay_out("ETH")
        await copy.pay_out("ETH")

    ending = "completed" if states[1] is TxKind.CONFIRMED else "failed"
    assert (await stage.status(swap), len(network.sent), len(await stage.tx_hashes())) == (ending, sent, 1)
    assert [line for line in await stage.log(swap) if line.startswith(("error", "swap_completed"))] == [
        "swap_completed" if ending == "completed" else "error payout payment_failed"
    ]


@pytest.mark.parametrize("table", ["payments", "payment_txs", "swaps", "events"])
@pytest.mark.parametrize("kind", [TxKind.PENDING, TxKind.DEAD])
async def test_a_crash_while_giving_up_leaves_nothing_half_saved(stage: Stage, table: str, kind: TxKind) -> None:
    async with stage.copy() as copy:
        swap, tx_hash = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR)
        force(stage, tx_hash, kind)
        stage.clock.advance(MINUTE)
        waiting = await stage.queue_payout(copy, **TO_OTHER_ETH)

        async with stage.crash_on_writing(table):
            await copy.pay_out("ETH")

        assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("paying_out", ["sent pending"])
        assert len(await stage.tx_hashes()) == 1

        await copy.pay_out("ETH")
        assert await failure(stage, swap) == failed(PAYOUT)
        assert (await stage.status(waiting), len(await stage.tx_hashes())) == ("paying_out", 2 if kind is TxKind.DEAD else 1)


@pytest.mark.parametrize("moment", ["before", "after"])
async def test_a_crash_while_asking_about_a_transaction_gives_nothing_up_and_sends_nothing_new(stage: Stage, moment: str) -> None:
    async with breaking(stage) as (network, copy):
        swap, tx_hash = await send(stage, copy, PAYOUT)
        await let_time_pass(stage, copy, HOUR)
        stage.clock.advance(MINUTE)
        getattr(network, moment)["tx_state"] = crash

        with pytest.raises(Crash):
            await copy.pay_out("ETH")

        assert await stage.status(swap) == "paying_out"

    async with stage.copy() as restarted:
        await restarted.pay_out("ETH")

    assert (await stage.status(swap), await stage.tx_hashes()) == ("failed", [tx_hash])
    assert stage.networks["ETH"].received(OTHER_ETH) == {}
