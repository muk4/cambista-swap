import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import session
from interfering_network import Crash, InterferingNetwork
from swapping import ETH_TO_SOL, PAYOUT_SOL, REFUND_ETH, SOL_TO_ETH

from cambista.chains.base import RejectedError, TxKind, TxState
from cambista.config import Config
from cambista.db.payments import read_last_tx_id

if TYPE_CHECKING:
    from asyncpg.pool import PoolConnectionProxy
    from interfering_network import Interference
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

OTHER_SOL = "Vote111111111111111111111111111111111111111"
TXS = "SELECT count(*) FROM payment_txs"
SAVE_A_TX_OF_THE_FIRST_PAYMENT = """
    INSERT INTO payment_txs (payment_id, tx_hash, raw_tx, chain_data, amount, state, confirmations)
    SELECT id, 'the first', '', '{}', amount, 'unknown', 0 FROM payments ORDER BY id LIMIT 1
"""
IS_ANOTHER_SESSION_WAITING_FOR_THIS_ONE = """
    SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
"""


async def crash() -> None:
    raise Crash


def meeting(copies: int) -> Interference:
    barrier = asyncio.Barrier(copies)

    async def meet() -> None:
        with contextlib.suppress(TimeoutError, asyncio.BrokenBarrierError):
            async with asyncio.timeout(1):
                await barrier.wait()

    return meet


async def tx_hashes(stage: Stage) -> list[object]:
    return await stage.column("SELECT tx_hash FROM payment_txs ORDER BY id")


def on_network(stage: Stage, address: str = PAYOUT_SOL) -> list[str]:
    return list(stage.networks["SOL"].received(address))


async def finish_after_a_restart(stage: Stage, swap: dict[str, str]) -> list[object]:
    async with stage.copy() as restarted:
        await stage.finish(restarted)

    hashes = await tx_hashes(stage)
    assert await stage.status(swap) == "completed"
    assert stage.paid_out(swap) == ["0.194"]
    assert hashes == on_network(stage)

    return hashes


@pytest.mark.parametrize(
    ("moment", "call", "txs_after_the_crash", "sent_after_the_crash"),
    [
        ("before", "sign", 0, 0),
        ("after", "sign", 0, 0),
        ("before", "broadcast", 1, 0),
        ("after", "broadcast", 1, 1),
    ],
)
async def test_a_crash_between_signing_saving_and_sending_never_pays_twice(
    stage: Stage,
    moment: str,
    call: str,
    txs_after_the_crash: int,
    sent_after_the_crash: int,
) -> None:
    network = InterferingNetwork(stage.networks["SOL"])
    getattr(network, moment)[call] = crash

    async with stage.copy(SOL=network) as crashing:
        swap = await stage.queue_payout(crashing)

        with pytest.raises(Crash):
            await crashing.pay_out()

    saved = await tx_hashes(stage)
    assert (len(saved), len(on_network(stage))) == (txs_after_the_crash, sent_after_the_crash)

    assert (await finish_after_a_restart(stage, swap))[:txs_after_the_crash] == saved


@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("call", ["tx_state", "broadcast"])
@pytest.mark.parametrize("blocks", [0, 1])
async def test_a_crash_between_sending_and_confirming_never_pays_twice(stage: Stage, moment: str, call: str, blocks: int) -> None:
    network = InterferingNetwork(stage.networks["SOL"])

    async with stage.copy(SOL=network) as crashing:
        swap = await stage.queue_payout(crashing)
        await crashing.pay_out()
        saved = await tx_hashes(stage)
        stage.networks["SOL"].forget(str(saved[0]))
        getattr(network, moment)[call] = crash

        with pytest.raises(Crash):
            await crashing.pay_out()

        stage.networks["SOL"].mine(blocks)

    assert await finish_after_a_restart(stage, swap) == saved


@pytest.mark.parametrize("table", ["payment_txs", "payments", "events"])
async def test_a_transaction_that_was_not_saved_is_not_sent(stage: Stage, table: str) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_payout(copy)

        async with stage.crash_on_writing(table):
            with pytest.raises(asyncpg.RaiseError):
                await copy.pay_out()

        assert (await tx_hashes(stage), on_network(stage)) == ([], [])
        assert (await stage.log(swap))[-1] == "rate_set 0.194 SOL"

        await stage.finish(copy)

    assert stage.paid_out(swap) == ["0.194"]


async def test_the_transaction_is_in_the_database_before_the_network_sees_it(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])
    saved_before_sending: list[list[object]] = []

    async def look() -> None:
        saved_before_sending.append(await tx_hashes(stage))

    network.before["broadcast"] = look

    async with stage.copy(SOL=network) as copy:
        await stage.queue_payout(copy)
        await copy.pay_out()

    assert saved_before_sending == [on_network(stage)]


async def test_the_network_refusing_a_repeated_send_is_not_a_failure(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])
    refusals: list[str] = []

    async with stage.copy(SOL=network) as copy:
        swap = await stage.queue_payout(copy)
        await copy.pay_out()
        sent = on_network(stage)

        async def refuse() -> None:
            refusals.append("already known")
            message = "already known"
            raise RejectedError(message)

        network.before["broadcast"] = refuse
        await copy.pay_out()
        await copy.pay_out()
        assert await stage.status(swap) == "paying_out"

        await stage.finish(copy)

    assert len(refusals) >= 2
    assert await stage.status(swap) == "completed"
    assert on_network(stage) == sent == await tx_hashes(stage)


async def test_a_lagging_node_that_does_not_know_a_mined_transaction_does_not_cause_a_second_one(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_payout(copy)
        stage.networks["SOL"].fall_behind()
        await copy.pay_out()
        stage.networks["SOL"].mine(3)
        await copy.pay_out()
        await copy.pay_out()
        assert await stage.status(swap) == "paying_out"
        assert await stage.column("SELECT state FROM payment_txs") == ["unknown"]

        stage.networks["SOL"].catch_up()
        await copy.pay_out()

    assert await stage.status(swap) == "completed"
    assert on_network(stage) == await tx_hashes(stage)
    assert stage.paid_out(swap) == ["0.194"]


async def test_a_transaction_the_network_dropped_is_sent_again_unchanged(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_payout(copy)
        sent: list[str] = []

        for _ in range(3):
            await copy.pay_out()
            sent += on_network(stage)
            stage.networks["SOL"].forget(sent[-1])

        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert len(sent) == 3
    assert set(sent) == set(on_network(stage)) == set(await tx_hashes(stage))
    assert len(on_network(stage)) == 1


async def test_two_copies_signing_the_same_payment_save_and_send_one_transaction(stage: Stage) -> None:
    first, second = InterferingNetwork(stage.networks["SOL"]), InterferingNetwork(stage.networks["SOL"])
    first.after["sign"] = second.after["sign"] = meeting(2)

    async with stage.copy(SOL=first) as old, stage.copy(SOL=second) as new:
        swap = await stage.queue_payout(old)
        await asyncio.gather(old.pay_out(), new.pay_out())

        assert (first.calls.count("sign"), second.calls.count("sign")) == (1, 1)
        assert first.calls.count("broadcast") + second.calls.count("broadcast") == 1
        assert len(await tx_hashes(stage)) == 1

        await asyncio.gather(stage.finish(old), stage.finish(new))

    assert await stage.status(swap) == "completed"
    assert on_network(stage) == await tx_hashes(stage)
    assert [line for line in await stage.log(swap) if line.startswith(("payout", "swap_c"))] == [
        "swap_created",
        "payout_sent",
        "payout_confirmed 1 1",
        "swap_completed",
    ]


async def test_two_copies_seeing_the_same_confirmations_save_each_step_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    eth = [InterferingNetwork(stage.networks["ETH"]) for _ in range(2)]
    sol = [InterferingNetwork(stage.networks["SOL"]) for _ in range(2)]
    eth[0].after["find_deposits"] = eth[1].after["find_deposits"] = meeting(2)
    eth[0].after["deposit_state"] = eth[1].after["deposit_state"] = meeting(2)
    sol[0].after["tx_state"] = sol[1].after["tx_state"] = meeting(2)
    swap = await stage.create()
    stage.deposit(swap)

    async with stage.copy(ETH=eth[0], SOL=sol[0]) as old, stage.copy(ETH=eth[1], SOL=sol[1]) as new:
        for blocks in (0, 2, 4):
            stage.networks["ETH"].mine(blocks)
            await asyncio.gather(old.find_deposits(), new.find_deposits())

        await old.pay_out()
        stage.networks["SOL"].mine()
        await asyncio.gather(old.pay_out(), new.pay_out())

    assert await stage.log(swap) == [
        "swap_created",
        "waiting_for_deposit ETH",
        "deposit_detected 0.01 ETH",
        "confirmations 0 deposit 6",
        "confirmations 2 deposit 6",
        "deposit_confirmed 6 6",
        "rate_set 0.194 SOL",
        "payout_sent",
        "confirmations 0 payout 1",
        "payout_confirmed 1 1",
        "swap_completed",
    ]
    assert await stage.column("SELECT count(*) FROM payments") == [1]
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


async def test_the_next_payout_waits_until_the_previous_one_is_in_a_block(stage: Stage) -> None:
    async with stage.copy() as copy:
        first = await stage.queue_payout(copy)
        second = await stage.queue_payout(copy, payout_address=OTHER_SOL)

        for _ in range(3):
            await copy.pay_out()

        assert (stage.paid_out(first), stage.paid_out(second)) == (["0.194"], [])

        stage.networks["SOL"].mine()
        await copy.pay_out()
        assert (await stage.status(first), stage.paid_out(second)) == ("completed", ["0.194"])


async def test_the_next_payout_goes_out_before_the_previous_one_has_all_its_confirmations(stage: Stage) -> None:
    async with stage.copy() as copy:
        first = await stage.queue_payout(copy, **SOL_TO_ETH)
        await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("ETH")
        await copy.pay_out("ETH")
        assert len(stage.networks["ETH"].received(REFUND_ETH)) == 1

        stage.networks["ETH"].mine()
        await copy.pay_out("ETH")

    assert len(stage.networks["ETH"].received(REFUND_ETH)) == 2
    assert (await stage.read(first))["confirmations"] == {"count": 1, "required": 6}


async def test_a_lagging_node_never_takes_payout_confirmations_back(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("ETH")
        stage.networks["ETH"].mine(3)
        await copy.pay_out("ETH")
        (tx_hash,) = stage.networks["ETH"].received(REFUND_ETH)
        stage.networks["ETH"].forced_states[tx_hash] = TxState(TxKind.PENDING, 1)
        await copy.pay_out("ETH")

    assert (await stage.read(swap))["confirmations"] == {"count": 3, "required": 6}
    assert (await stage.log(swap))[-1] == "confirmations 3 payout 6"


async def test_the_next_payout_waits_while_the_network_does_not_say_what_happened_to_the_previous_one(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])

    async def fail() -> None:
        message = "the provider is down"
        raise ConnectionError(message)

    async with stage.copy(SOL=network) as copy:
        first = await stage.queue_payout(copy)
        second = await stage.queue_payout(copy, payout_address=OTHER_SOL)
        await copy.pay_out()
        network.before["tx_state"] = fail
        await copy.pay_out()
        assert (stage.paid_out(first), stage.paid_out(second)) == (["0.194"], [])

        del network.before["tx_state"]
        await stage.finish(copy)

    assert (await stage.status(first), await stage.status(second)) == ("completed", "completed")


async def test_a_copy_that_signed_while_another_one_was_sending_throws_its_transaction_away(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])

    async with stage.copy() as other, stage.copy(SOL=network) as slow:
        first = await stage.queue_payout(other)
        second = await stage.queue_payout(other, payout_address=OTHER_SOL)

        async def the_other_copy_pays_the_first_one() -> None:
            network.before.clear()
            await other.pay_out()
            message = "this node refuses the first payment"
            raise RejectedError(message)

        network.before["sign"] = the_other_copy_pays_the_first_one
        await slow.pay_out()

        assert network.calls == ["sign", "sign"]
        assert (stage.paid_out(first), stage.paid_out(second)) == (["0.194"], [])
        assert len(await tx_hashes(stage)) == 1

        await stage.finish(slow)

    assert (stage.paid_out(first), stage.paid_out(second)) == (["0.194"], ["0.194"])


async def test_a_copy_waits_for_another_one_that_is_saving_a_transaction_and_then_throws_its_own_away(stage: Stage) -> None:
    stage.networks["SOL"].refused_addresses.add(PAYOUT_SOL)

    async with stage.copy() as copy, session(stage.database_url) as other:
        await stage.queue_payout(copy)
        second = await stage.queue_payout(copy, payout_address=OTHER_SOL)

        async with other.transaction():
            await other.execute("SELECT cursor FROM chain_state WHERE asset = 'SOL' FOR UPDATE")
            await other.execute(SAVE_A_TX_OF_THE_FIRST_PAYMENT)
            await other.execute("UPDATE payments SET status = 'sent' WHERE id = (SELECT min(id) FROM payments)")
            paying = asyncio.create_task(copy.pay_out())

            async with asyncio.timeout(10):
                while not paying.done() and not await other.fetchval(IS_ANOTHER_SESSION_WAITING_FOR_THIS_ONE):
                    pass

        await paying

    assert await tx_hashes(stage) == ["the first"]
    assert stage.paid_out(second) == []


async def test_a_copy_reads_its_ledger_from_one_moment(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    network = InterferingNetwork(stage.networks["SOL"])

    async def refuse_the_first_payment() -> None:
        network.before.clear()
        message = "this node refuses the first payment"
        raise RejectedError(message)

    network.before["sign"] = refuse_the_first_payment

    async with stage.copy() as other, stage.copy(SOL=network) as slow:
        first = await stage.queue_payout(other)
        second = await stage.queue_payout(other, payout_address=OTHER_SOL)

        async def pay_the_first_one_and_read(connection: PoolConnectionProxy, asset: str) -> int | None:
            monkeypatch.undo()
            await other.pay_out()

            return await read_last_tx_id(connection, asset)

        monkeypatch.setattr("cambista.db.payments.read_last_tx_id", pay_the_first_one_and_read)
        await slow.pay_out()

    assert network.calls == ["sign", "sign"]
    assert (stage.paid_out(first), stage.paid_out(second)) == (["0.194"], [])


async def test_a_payout_that_cannot_be_signed_does_not_hold_back_the_others_and_is_tried_again(stage: Stage) -> None:
    stage.networks["SOL"].refused_addresses.add(PAYOUT_SOL)

    async with stage.copy() as copy:
        refused = await stage.queue_payout(copy)
        good = await stage.queue_payout(copy, payout_address=OTHER_SOL)
        await stage.finish(copy)

        assert (await stage.status(refused), await stage.status(good)) == ("paying_out", "completed")
        assert await stage.column(TXS) == [1]

        stage.networks["SOL"].refused_addresses.clear()
        await stage.finish(copy)

    assert await stage.status(refused) == "completed"


@pytest.mark.parametrize("state", [TxState(TxKind.DEAD), TxState(TxKind.REVERTED, 1)])
async def test_nothing_more_is_sent_for_a_transaction_that_failed(stage: Stage, state: TxState) -> None:
    network = InterferingNetwork(stage.networks["SOL"])

    async with stage.copy(SOL=network) as copy:
        failed = await stage.queue_payout(copy)
        await copy.pay_out()
        (tx_hash,) = on_network(stage)
        stage.networks["SOL"].forced_states[tx_hash] = state
        good = await stage.queue_payout(copy, payout_address=OTHER_SOL)
        network.calls.clear()
        await stage.finish(copy)

    assert (network.calls.count("sign"), network.calls.count("broadcast")) == (1, 1)
    assert on_network(stage) == [tx_hash]
    assert await stage.column("SELECT state FROM payment_txs ORDER BY id") == [state.kind.value, "confirmed"]
    assert (await stage.status(failed), await stage.status(good)) == ("paying_out", "completed")


async def test_a_swap_that_is_no_longer_paying_out_is_not_paid(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])

    async def fail_the_swap() -> None:
        async with session(stage.database_url) as owner:
            await owner.execute("UPDATE swaps SET status = 'failed'")

    network.after["sign"] = fail_the_swap

    async with stage.copy(SOL=network) as copy:
        await stage.queue_payout(copy)
        await copy.pay_out()

    assert (await tx_hashes(stage), on_network(stage)) == ([], [])


async def test_no_lock_is_held_during_a_network_call(stage: Stage) -> None:
    async def take_every_lock() -> None:
        async with session(stage.database_url) as other, other.transaction():
            for table in ("chain_state", "swaps", "deposits", "payments", "payment_txs"):
                await other.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE NOWAIT")

    networks = {asset: InterferingNetwork(network) for asset, network in stage.networks.items()}
    calls = ("find_deposits", "deposit_state", "sign", "broadcast", "tx_state")

    for network in networks.values():
        network.before = dict.fromkeys(calls, take_every_lock)

    async with stage.copy(**networks) as copy:
        swap = await stage.create()
        stage.deposit(swap)
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert {call for network in networks.values() for call in network.calls} == set(calls)


@pytest.mark.parametrize("call", ["find_deposits", "deposit_state", "sign", "broadcast", "tx_state"])
async def test_a_network_that_never_answers_is_given_up_on_and_asked_again(stage: Stage, call: str) -> None:
    networks = {asset: InterferingNetwork(network) for asset, network in stage.networks.items()}
    swap = await stage.create()
    stage.deposit(swap)

    async def never() -> None:
        await asyncio.Event().wait()

    async with stage.copy(Config(database_url="", network_timeout_seconds=0.05), **networks) as copy, asyncio.timeout(15):
        for network in networks.values():
            network.before[call] = never

        for _ in range(3):
            for loop in copy.loops.values():
                with contextlib.suppress(TimeoutError):
                    await loop()

            for network in stage.networks.values():
                network.mine(6)

        assert await stage.status(swap) != "completed"

        for network in networks.values():
            network.before.clear()

        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert stage.paid_out(swap) == ["0.194"]


async def paid(copy: Copy, stage: Stage) -> None:
    await stage.queue_payout(copy)
    await copy.pay_out()


COPY_PAYMENT = """
    INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status)
    SELECT {kind}, swap_id, {deposit}, asset, to_address, amount, status FROM payments
"""
COPY_DEPOSIT = """
    INSERT INTO deposits (swap_id, tx_hash, amount, is_main, state, confirmations, detected_at)
    SELECT swap_id, {tx_hash}, amount, {is_main}, state, confirmations, detected_at FROM deposits LIMIT 1
"""


@pytest.mark.parametrize(
    ("statement", "guarantee"),
    [
        (COPY_PAYMENT.format(kind="'payout'", deposit="deposit_id"), "one_payout"),
        (COPY_PAYMENT.format(kind="'refund'", deposit="deposit_id"), "one_payout_or_refund_of_a_deposit"),
        (COPY_PAYMENT.format(kind="'payout'", deposit="(SELECT max(id) FROM deposits)"), "one_payout_of_a_swap"),
        (COPY_DEPOSIT.format(tx_hash="tx_hash", is_main="false"), "deposits_swap_id_tx_hash_key"),
        (COPY_DEPOSIT.format(tx_hash="'another'", is_main="true"), "one_main_deposit_of_a_swap"),
        (
            """
            INSERT INTO payment_txs (payment_id, tx_hash, raw_tx, chain_data, amount, state, confirmations)
            SELECT payment_id, 'another', raw_tx, chain_data, amount, state, confirmations FROM payment_txs
            """,
            "payment_txs_payment_id_key",
        ),
    ],
)
async def test_the_database_itself_refuses_to_break_the_money_rules(stage: Stage, statement: str, guarantee: str) -> None:
    async with stage.copy() as copy, session(stage.database_url) as owner:
        await paid(copy, stage)
        await owner.execute(COPY_DEPOSIT.format(tx_hash="'a further one'", is_main="false"))

        with pytest.raises(asyncpg.UniqueViolationError, match=guarantee):
            await owner.execute(statement)


async def test_the_database_refuses_a_payout_without_its_swap_or_deposit(stage: Stage) -> None:
    async with stage.copy() as copy, session(stage.database_url) as owner:
        await paid(copy, stage)

        for statement in ("UPDATE payments SET swap_id = NULL", "UPDATE payments SET deposit_id = NULL"):
            with pytest.raises(asyncpg.CheckViolationError):
                await owner.execute(statement)


async def test_payouts_of_two_networks_do_not_wait_for_each_other(stage: Stage) -> None:
    async with stage.copy() as copy:
        to_sol, to_eth = await stage.queue_payout(copy, **ETH_TO_SOL), await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("SOL")
        await copy.pay_out("ETH")

    assert (stage.paid_out(to_sol), stage.paid_out(to_eth)) == (["0.194"], ["0.00485"])
