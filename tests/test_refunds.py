import asyncio
import logging
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import session
from interfering_network import Crash, InterferingNetwork, crash, meeting
from stage import wait_until_blocked
from swapping import REFUND_ETH, SOL_TO_ETH

from cambista.chains.base import AmountBelowFeeError, ProviderUnavailableError, TxKind, TxState
from cambista.config import OFFER, Config

if TYPE_CHECKING:
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

OTHER_ETH = "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359"
THIRD_ETH = "0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb"
STORY = [
    "swap_created",
    "waiting_for_deposit ETH",
    "deposit_detected 0.5 ETH",
    "amount_outside_tolerance",
    "confirmations 0 deposit 6",
    "deposit_confirmed 6 6",
    "refund_sent",
    "confirmations 0 refund 6",
    "refund_confirmed 6 6",
]
CALLS = ["find_deposits", "deposit_state", "sign", "broadcast", "tx_state"]
PAYMENTS = "SELECT kind || ' ' || status FROM payments ORDER BY id"


async def shown(stage: Stage, swap: dict[str, str]) -> tuple[object, ...]:
    body = await stage.read(swap)

    return body["status"], body["reason"], body["refund"], body["confirmations"]


async def assert_refunded_once(stage: Stage, swap: dict[str, str]) -> None:
    assert await stage.status(swap) == "refunded"
    assert (stage.refunded(swap), stage.paid_out(swap)) == (["0.4999"], [])
    assert await stage.tx_hashes() == list(stage.networks["ETH"].received(REFUND_ETH))
    assert await stage.column(PAYMENTS) == ["refund confirmed"]


async def test_a_wrong_amount_goes_back_from_the_deposit_address_minus_the_fee(stage: Stage) -> None:
    swap = await stage.create()
    stage.deposit(swap, "0.5")
    received = {"received_amount": "0.5", "sent_amount": None}
    returned = {"received_amount": "0.5", "sent_amount": "0.4999"}
    progress = [
        (0, "refunding", received, 0),
        (5, "refunding", received, 5),
        (1, "refunding", returned, 0),
        (2, "refunding", returned, 2),
        (4, "refunded", returned, 6),
    ]

    async with stage.copy() as copy:
        for blocks, status, refund, count in progress:
            stage.networks["ETH"].mine(blocks)
            await copy.work()
            assert await shown(stage, swap) == (status, "wrong_amount", refund, {"count": count, "required": 6})

    assert (await stage.read(swap))["received_amount"] is None
    assert await stage.log(swap) == [*STORY[:5], "confirmations 5 deposit 6", *STORY[5:8], "confirmations 2 refund 6", STORY[8]]
    assert stage.networks["ETH"].held(swap["deposit_address"]) == 0
    await assert_refunded_once(stage, swap)


async def test_a_refund_in_the_other_direction_uses_the_other_network(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_refund(copy, "0.05", **SOL_TO_ETH)
        await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap), stage.paid_out(swap)) == ("refunded", ["0.04999"], [])


@pytest.mark.parametrize(
    ("amount", "end", "refunded"),
    [
        ("0.009799999999999999", "refunded", ["0.009699999999999999"]),
        ("0.0098", "completed", []),
        ("0.0102", "completed", []),
        ("0.010200000000000001", "refunded", ["0.010100000000000001"]),
    ],
)
async def test_the_edges_of_the_tolerance_decide_between_a_payout_and_a_refund(stage: Stage, amount: str, end: str, refunded: list[str]) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_refund(copy, amount)
        await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap)) == (end, refunded)
    assert len(stage.paid_out(swap)) + len(refunded) == 1


@pytest.mark.parametrize("amount", ["0.0001", "0.000099999999999999", "0.000000000000000001"])
async def test_a_deposit_the_fee_takes_whole_fails_the_swap_and_nothing_is_sent(stage: Stage, amount: str) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_refund(copy, amount)
        assert await stage.status(swap) == "refunding"

        await stage.finish(copy)
        stage.networks["ETH"].fee = Decimal(0)
        await stage.finish(copy)

    refund = {"received_amount": amount, "sent_amount": None}
    assert (await shown(stage, swap))[:3] == ("failed", "below_fee", refund)
    assert (await stage.log(swap))[-2:] == ["deposit_confirmed 6 6", "error below_fee"]
    assert (stage.refunded(swap), stage.paid_out(swap), await stage.tx_hashes()) == ([], [], [])
    assert await stage.column(PAYMENTS) == ["refund failed"]


async def test_the_fee_is_the_one_at_signing_and_stays_after_it(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_refund(copy)
        stage.networks["ETH"].fee = Decimal("0.123")
        await copy.pay_out("ETH")
        stage.networks["ETH"].fee = Decimal("0.4")
        stage.networks["ETH"].forget(str((await stage.tx_hashes())[0]))
        await stage.finish(copy)

    assert (await stage.read(swap))["refund"] == {"received_amount": "0.5", "sent_amount": "0.377"}
    assert stage.refunded(swap) == ["0.377"]


async def test_a_fee_that_rose_above_the_deposit_before_signing_fails_the_swap(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_refund(copy)
        stage.networks["ETH"].fee = Decimal("0.5")
        await stage.finish(copy)

    assert (await shown(stage, swap))[:2] == ("failed", "below_fee")
    assert await stage.tx_hashes() == []


@pytest.mark.parametrize("state", [TxState(TxKind.UNKNOWN), TxState(TxKind.PENDING, 5), TxState(TxKind.DEAD), TxState(TxKind.REVERTED, 6)])
async def test_a_wrong_deposit_is_not_refunded_until_it_is_confirmed(stage: Stage, state: TxState) -> None:
    swap = await stage.create()
    tx_hash = stage.deposit(swap, "0.5")
    stage.networks["ETH"].forced_states[tx_hash] = state

    async with stage.copy() as copy:
        await stage.finish(copy)
        assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("refunding", [])

        del stage.networks["ETH"].forced_states[tx_hash]
        await stage.finish(copy)

    await assert_refunded_once(stage, swap)


@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("call", CALLS)
async def test_a_crash_around_any_network_call_never_refunds_twice(stage: Stage, moment: str, call: str) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    getattr(network, moment)[call] = crash
    swap = await stage.create()
    stage.deposit(swap, "0.5")

    async with stage.copy(ETH=network) as crashing:
        with pytest.raises(Crash):
            await stage.finish(crashing)

    saved = await stage.tx_hashes()

    async with stage.copy() as restarted:
        await stage.finish(restarted, passes=5)

    await assert_refunded_once(stage, swap)
    assert (await stage.tx_hashes())[: len(saved)] == saved
    assert [line for line in await stage.log(swap) if line in STORY] == STORY


@pytest.mark.parametrize("table", ["chain_state", "deposits", "swaps", "events", "payments", "payment_txs"])
async def test_a_crash_while_saving_never_leaves_half_a_refund(stage: Stage, table: str) -> None:
    swap = await stage.create()
    stage.deposit(swap, "0.5")

    async with stage.copy() as copy:
        for loop in ("ETH deposit loop", "ETH deposit loop", "ETH payment loop", "ETH payment loop"):
            async with stage.crash_on_writing(table):
                await asyncio.gather(copy.loops[loop](), return_exceptions=True)

            await copy.loops[loop]()
            stage.networks["ETH"].mine(6)

    await assert_refunded_once(stage, swap)
    assert await stage.log(swap) == STORY


async def test_two_copies_doing_everything_at_once_refund_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    networks = [InterferingNetwork(stage.networks["ETH"]) for _ in range(2)]

    for call in CALLS:
        networks[0].after[call] = networks[1].after[call] = meeting(2)

    swap = await stage.create()
    stage.deposit(swap, "0.5")

    async with stage.copy(ETH=networks[0]) as old, stage.copy(ETH=networks[1]) as new:
        for blocks in (0, 6, 0, 6):
            stage.networks["ETH"].mine(blocks)
            await asyncio.gather(*(loop() for copy in (old, new) for loop in copy.loops.values()))

        await asyncio.gather(old.work(), new.work())

    assert [network.calls.count("sign") for network in networks] == [1, 1]
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    await assert_refunded_once(stage, swap)
    assert await stage.log(swap) == STORY


async def test_two_copies_that_disagree_about_the_same_deposit_settle_it_once(stage: Stage) -> None:
    networks = [InterferingNetwork(stage.networks["ETH"]) for _ in range(2)]
    networks[0].after = {"find_deposits": meeting(2), "deposit_state": meeting(2)}
    networks[1].after = networks[0].after
    generous = Config(database_url="", offer=replace(OFFER, deposit_tolerance=Decimal(100)))
    swap = await stage.create()
    stage.deposit(swap, "0.5")
    stage.networks["ETH"].mine(6)

    async with stage.copy(ETH=networks[0]) as strict, stage.copy(generous, ETH=networks[1]) as lenient:
        await asyncio.gather(strict.find_deposits(), lenient.find_deposits())
        assert len(await stage.column(PAYMENTS)) == 1

        await stage.finish(strict)
        await stage.finish(lenient)

    assert len(stage.refunded(swap)) + len(stage.paid_out(swap)) == 1
    assert len(await stage.column(PAYMENTS)) == len(await stage.tx_hashes()) == 1


@pytest.mark.parametrize("kinds", [("payout", "refund"), ("refund", "payout")])
async def test_the_database_lets_only_one_of_a_payout_and_a_refund_through(stage: Stage, kinds: tuple[str, str]) -> None:
    insert = "INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status) SELECT $1, swap_id, id, 'ETH', 'x', 1, 'queued'"

    async with stage.copy() as copy, session(stage.database_url) as first, session(stage.database_url) as second:
        stage.deposit(await stage.create())
        await copy.find_deposits()

        async with first.transaction():
            await first.execute(f"{insert} FROM deposits", kinds[0])
            later = asyncio.create_task(second.execute(f"{insert} FROM deposits", kinds[1]))
            await wait_until_blocked(first, later)

        with pytest.raises(asyncpg.UniqueViolationError, match="one_payout_or_refund_of_a_deposit"):
            await later

    assert await stage.column(PAYMENTS) == [f"{kinds[0]} queued"]


async def test_addresses_do_not_wait_for_each_other(stage: Stage) -> None:
    async with stage.copy() as copy:
        payout = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": OTHER_ETH})
        await copy.pay_out("ETH")
        refunds = [await stage.queue_refund(copy, amount) for amount in ("0.5", "0.6")]
        stage.networks["ETH"].forced_states |= {str(tx_hash): TxState(TxKind.PENDING) for tx_hash in await stage.tx_hashes()}
        await copy.pay_out("ETH")
        assert (stage.paid_out(payout), stage.refunded(refunds[0])) == (["0.00485"], ["0.4999", "0.5999"])

        stuck = str((await stage.tx_hashes())[1])
        stage.networks["ETH"].forced_states = {stuck: TxState(TxKind.PENDING)}
        await stage.finish(copy)

        assert [await stage.status(swap) for swap in (payout, *refunds)] == ["completed", "refunding", "refunded"]


async def queue_a_second_refund_from_the_same_address(stage: Stage, copy: Copy) -> dict[str, str]:
    swap = await stage.queue_refund(copy)
    stage.deposit(swap, "0.3")
    await copy.find_deposits()

    async with session(stage.database_url) as owner:
        await owner.execute(
            """
            INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status)
            SELECT 'refund', swap_id, (SELECT max(id) FROM deposits), asset, to_address, 0.3, status FROM payments
            """,
        )

    return swap


async def test_two_refunds_from_the_same_address_go_one_after_the_other(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await queue_a_second_refund_from_the_same_address(stage, copy)
        await copy.pay_out("ETH")
        await copy.pay_out("ETH")
        assert stage.refunded(swap) == ["0.4999"]

        stage.networks["ETH"].mine()
        await copy.pay_out("ETH")
        assert stage.refunded(swap) == ["0.4999", "0.2999"]


async def test_a_signature_is_thrown_away_when_the_same_address_signed_meanwhile(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy() as other, stage.copy(ETH=network) as slow:
        swap = await queue_a_second_refund_from_the_same_address(stage, other)

        async def leave_the_first_one_to_the_other_copy() -> None:
            network.before.clear()
            await other.pay_out("ETH")
            message = "this node sees a higher fee"
            raise AmountBelowFeeError(message)

        network.before["sign"] = leave_the_first_one_to_the_other_copy
        await slow.pay_out("ETH")

    assert network.calls == ["sign", "sign"]
    assert (await stage.status(swap), stage.refunded(swap)) == ("refunding", ["0.4999"])
    assert len(await stage.tx_hashes()) == 1


async def test_a_signature_is_kept_when_another_address_signed_meanwhile(stage: Stage) -> None:
    slow_network, other_network = InterferingNetwork(stage.networks["ETH"]), InterferingNetwork(stage.networks["ETH"])

    fail_the_next_signing(other_network, ProviderUnavailableError("this node does not answer"))

    async with stage.copy(ETH=other_network) as other, stage.copy(ETH=slow_network) as slow:
        refund = await stage.queue_refund(other)

        async def pay_out_from_the_wallet() -> None:
            await stage.queue_payout(other, **{**SOL_TO_ETH, "payout_address": OTHER_ETH})
            await other.pay_out("ETH")
            assert len(await stage.tx_hashes()) == 1

        slow_network.before["sign"] = pay_out_from_the_wallet
        await slow.pay_out("ETH")

    assert stage.refunded(refund) == ["0.4999"]
    assert len(await stage.tx_hashes()) == 2


async def test_a_refund_that_cannot_be_signed_is_tried_again_and_holds_nothing_back(stage: Stage) -> None:
    stage.networks["ETH"].refused_addresses.add(REFUND_ETH)

    async with stage.copy() as copy:
        refused = await stage.queue_refund(copy)
        payout = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": OTHER_ETH})
        await stage.finish(copy)
        assert (await stage.status(refused), await stage.status(payout)) == ("refunding", "completed")

        stage.networks["ETH"].refused_addresses.clear()
        stage.clock.advance(60)
        await stage.finish(copy)

    assert (await stage.status(refused), stage.refunded(refused)) == ("refunded", ["0.4999"])


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE swaps SET status = 'failed'",
        "UPDATE swaps SET status = 'paying_out'",
        "UPDATE swaps SET status = 'completed'",
        "UPDATE payments SET status = 'failed'",
    ],
)
async def test_a_refund_that_stopped_being_due_during_the_signing_is_not_sent(stage: Stage, change: str) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async def stop_the_refund() -> None:
        async with session(stage.database_url) as owner:
            await owner.execute(change)

    network.after["sign"] = stop_the_refund

    async with stage.copy(ETH=network) as copy:
        swap = await stage.queue_refund(copy)
        await copy.pay_out("ETH")

    assert (await stage.tx_hashes(), stage.refunded(swap)) == ([], [])


async def test_further_deposits_are_recorded_and_change_nothing_in_the_refund(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        stage.deposit(swap, "0.5")
        await copy.find_deposits()
        stage.deposit(swap)
        await stage.finish(copy)
        stage.deposit(swap, "0.3")
        await stage.finish(copy)

    await assert_refunded_once(stage, swap)
    assert await stage.log(swap) == STORY
    assert await stage.column("SELECT is_main FROM deposits ORDER BY id") == [True, False]
    assert stage.networks["ETH"].held(swap["deposit_address"]) == Decimal("0.31")


async def test_a_wrong_deposit_noted_by_an_older_copy_is_refunded(stage: Stage) -> None:
    swap = await stage.create()
    tx_hash = stage.deposit(swap, "0.5")
    _, cursor = await stage.networks["ETH"].find_deposits([], None)

    async with session(stage.database_url) as older_copy:
        await older_copy.execute(
            """
            INSERT INTO deposits (swap_id, tx_hash, amount, is_main, state, confirmations, detected_at)
            VALUES ($1, $2, 0.5, true, 'pending', 0, now())
            """,
            swap["id"],
            tx_hash,
        )
        await older_copy.execute("UPDATE chain_state SET cursor = $1 WHERE asset = 'ETH'", cursor)

    assert (await shown(stage, swap))[2:] == (None, None)

    async with stage.copy() as copy:
        await stage.finish(copy)

    await assert_refunded_once(stage, swap)
    assert await stage.log(swap) == [*STORY[:2], *STORY[3:]]


@pytest.mark.parametrize("reason", ["wrong_amount", "late_deposit", "below_fee", "no_confirmations", "payment_failed"])
async def test_a_reason_saved_by_another_version_does_not_stop_the_deposits_of_others(stage: Stage, reason: str) -> None:
    async with stage.copy() as copy:
        other = await stage.queue_refund(copy)

        async with session(stage.database_url) as another_version:
            await another_version.execute("UPDATE swaps SET reason = $1", reason)

        stage.deposit(other)
        swap = await stage.queue_payout(copy)

    assert (await stage.read(other))["reason"] == reason
    assert await stage.status(swap) == "paying_out"


def fail_the_next_signing(network: InterferingNetwork, error: Exception) -> None:
    async def fail() -> None:
        network.before.clear()
        raise error

    network.before["sign"] = fail


@pytest.mark.parametrize(
    ("error", "level", "wait"),
    [
        (TimeoutError(), logging.WARNING, 0),
        (ConnectionError("the provider is down"), logging.WARNING, 0),
        (ValueError("not an answer"), logging.ERROR, 60),
    ],
)
async def test_a_signing_that_breaks_holds_nothing_back_and_is_tried_again(
    stage: Stage, error: Exception, level: int, wait: int, caplog: pytest.LogCaptureFixture
) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        broken = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": OTHER_ETH})
        behind_it = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": THIRD_ETH})
        refund = await stage.queue_refund(copy)

        fail_the_next_signing(network, error)
        await copy.pay_out("ETH")
        assert (stage.paid_out(broken), stage.paid_out(behind_it), stage.refunded(refund)) == ([], ["0.00485"], ["0.4999"])
        assert network.calls.count("sign") == 3
        assert [record.levelno for record in caplog.records if record.levelno >= logging.WARNING] == [level]
        assert type(error).__name__ in caplog.text

        stage.clock.advance(wait)
        await stage.finish(copy)

    assert [await stage.status(swap) for swap in (broken, behind_it, refund)] == ["completed", "completed", "refunded"]


async def test_stopping_the_loop_during_a_signing_stops_it_at_once(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    is_signing = asyncio.Event()

    async def never() -> None:
        is_signing.set()
        await asyncio.Event().wait()

    network.before["sign"] = never

    async with stage.copy(ETH=network) as copy, asyncio.timeout(15):
        for amount in ("0.5", "0.6"):
            await stage.queue_refund(copy, amount)

        paying = asyncio.create_task(copy.pay_out("ETH"))
        await is_signing.wait()
        paying.cancel()

        with pytest.raises(asyncio.CancelledError):
            await paying

    assert network.calls.count("sign") == 1


async def test_a_payout_said_to_be_below_the_fee_waits_and_holds_nothing_back(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        odd = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": OTHER_ETH})
        good = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": THIRD_ETH})
        fail_the_next_signing(network, AmountBelowFeeError("the fee takes all of it"))
        await copy.pay_out("ETH")
        assert (await stage.status(odd), stage.paid_out(odd), stage.paid_out(good)) == ("paying_out", [], ["0.00485"])

        stage.clock.advance(60)
        await stage.finish(copy)

    assert (await stage.status(odd), stage.paid_out(odd)) == ("completed", ["0.00485"])
