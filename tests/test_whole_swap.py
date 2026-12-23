from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import session
from interfering_network import InterferingNetwork
from swapping import SOL_TO_ETH

from cambista.chains.base import TxKind, TxState
from cambista.config import OFFER, Config
from cambista.domain.fees import RateType

if TYPE_CHECKING:
    from stage import Stage

pytestmark = pytest.mark.anyio

OPENING = ["swap_created", "waiting_for_deposit ETH"]


async def shown(stage: Stage, swap: dict[str, str]) -> tuple[object, ...]:
    body = await stage.read(swap)

    return body["status"], body["received_amount"], body["payout_amount"], body["confirmations"]


async def test_a_correct_deposit_leads_to_a_payout_in_the_other_coin(stage: Stage) -> None:
    swap = await stage.create()

    async with stage.copy() as copy:
        await copy.work()
        assert await shown(stage, swap) == ("waiting_deposit", None, "0.194", None)

        stage.clock.advance(60)
        stage.deposit(swap, "0.0102")
        await copy.work()
        assert await shown(stage, swap) == ("confirming", None, "0.194", {"count": 0, "required": 6})

        stage.networks["ETH"].mine(5)
        await copy.work()
        await copy.work()
        assert await shown(stage, swap) == ("confirming", None, "0.194", {"count": 5, "required": 6})
        assert stage.paid_out(swap) == []

        stage.networks["ETH"].mine()
        await copy.find_deposits()
        assert await shown(stage, swap) == ("paying_out", "0.0102", "0.19788", {"count": 0, "required": 1})

        await copy.work()
        await copy.work()
        assert await shown(stage, swap) == ("paying_out", "0.0102", "0.19788", {"count": 0, "required": 1})

        stage.networks["SOL"].mine(3)
        await copy.work()
        await copy.work()

    assert await shown(stage, swap) == ("completed", "0.0102", "0.19788", {"count": 1, "required": 1})
    assert stage.paid_out(swap) == ["0.19788"]
    assert await stage.log(swap) == [
        *OPENING,
        "deposit_detected 0.0102 ETH",
        "confirmations 0 deposit 6",
        "confirmations 5 deposit 6",
        "deposit_confirmed 6 6",
        "rate_set 0.19788 SOL",
        "payout_sent",
        "confirmations 0 payout 1",
        "payout_confirmed 1 1",
        "swap_completed",
    ]
    assert await stage.column("SELECT DISTINCT to_char(created_at, 'HH24:MI') FROM events ORDER BY 1") == ["12:04", "12:05"]


async def test_the_other_direction_counts_the_payout_confirmations(stage: Stage) -> None:
    swap = await stage.create(**SOL_TO_ETH)
    stage.deposit(swap)

    async with stage.copy() as copy:
        await copy.work()
        stage.networks["SOL"].mine()
        await copy.work()
        await copy.work()
        stage.networks["ETH"].mine(2)
        await copy.work()
        assert await shown(stage, swap) == ("paying_out", "0.1", "0.00485", {"count": 2, "required": 6})

        stage.networks["ETH"].mine(4)
        await copy.work()

    assert await shown(stage, swap) == ("completed", "0.1", "0.00485", {"count": 6, "required": 6})
    assert stage.paid_out(swap) == ["0.00485"]
    assert "confirmations 2 payout 6" in await stage.log(swap)


async def test_a_floating_rate_is_taken_when_the_deposit_is_confirmed_and_not_before_or_after(stage: Stage) -> None:
    floating, fixed = await stage.create(), await stage.create(rate_type="fixed")
    stage.deposit(floating)
    stage.deposit(fixed)

    async with stage.copy() as copy:
        await copy.work()
        await stage.set_price("ETH", "3200")
        stage.networks["ETH"].mine(6)
        await copy.find_deposits()
        await stage.set_price("ETH", "6400")
        await stage.finish(copy)

    assert (await stage.read(floating))["payout_amount"] == "0.388"
    assert (await stage.read(fixed))["payout_amount"] == "0.192"
    assert sorted(stage.paid_out(floating)) == ["0.192", "0.388"]


async def test_a_fee_changed_in_the_configuration_applies_only_to_new_swaps(stage: Stage) -> None:
    swaps = [await stage.create(), await stage.create(rate_type="fixed")]
    raised = replace(OFFER, fees={RateType.FLOATING: Decimal("0.5"), RateType.FIXED: Decimal("0.5")})

    for swap in swaps:
        stage.deposit(swap)

    async with stage.copy(Config(database_url="", offer=raised)) as copy:
        await stage.finish(copy)

    assert sorted(stage.paid_out(swaps[0])) == ["0.192", "0.194"]


async def test_a_swap_saved_by_an_older_copy_that_knows_no_fee_is_paid_out(stage: Stage) -> None:
    async with session(stage.database_url) as older_copy:
        await older_copy.execute(
            """
            INSERT INTO swaps (id, deposit_asset, payout_asset, rate_type, status, deposit_amount, payout_amount, rate,
                payout_address, refund_address, deposit_index, deposit_address, expires_at)
            VALUES (gen_random_uuid(), 'ETH', 'SOL', 'fixed', 'waiting_deposit', 0.01, 0.192, 20.000000000, 'old', 'old', 9, 'memory-eth-9', now())
            """,
        )

    stage.networks["ETH"].pay("memory-eth-9", Decimal("0.01"))

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert list(stage.networks["SOL"].received("old").values()) == [Decimal("0.192")]
    assert await stage.column("SELECT status FROM swaps") == ["completed"]


@pytest.mark.parametrize("wrong", ["0.0097", "0.0103", "0.000001", "5"])
async def test_a_first_deposit_outside_the_tolerance_never_leads_to_a_payout(stage: Stage, wrong: str) -> None:
    swap = await stage.create()
    stage.deposit(swap, wrong)

    async with stage.copy() as copy:
        await stage.finish(copy)
        stage.deposit(swap)
        await stage.finish(copy)

    assert await stage.status(swap) == "waiting_deposit"
    assert await stage.log(swap) == [*OPENING, f"deposit_detected {wrong} ETH"]
    assert await stage.column("SELECT count(*) FROM payments") == [0]
    assert await stage.column("SELECT is_main FROM deposits ORDER BY id") == [True, False]


async def test_a_further_deposit_is_recorded_and_changes_nothing(stage: Stage) -> None:
    swap = await stage.create()
    stage.deposit(swap)

    async with stage.copy() as copy:
        await copy.work()
        stage.deposit(swap)
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert stage.paid_out(swap) == ["0.194"]
    assert await stage.column("SELECT is_main FROM deposits ORDER BY id") == [True, False]
    assert [line for line in await stage.log(swap) if line.startswith("deposit_detected")] == ["deposit_detected 0.01 ETH"]


async def test_neither_an_empty_transfer_nor_a_passed_deadline_stops_a_correct_deposit(stage: Stage) -> None:
    swap = await stage.create()
    stage.deposit(swap, "0")
    stage.clock.advance(7201)
    stage.deposit(swap)

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert await stage.column("SELECT count(*) FROM deposits") == [1]


@pytest.mark.parametrize("state", [TxState(TxKind.UNKNOWN), TxState(TxKind.DEAD), TxState(TxKind.REVERTED, 6)])
async def test_a_deposit_the_network_does_not_confirm_is_waited_for_without_a_payout(stage: Stage, state: TxState) -> None:
    swap = await stage.create()
    tx_hash = stage.deposit(swap)

    async with stage.copy() as copy:
        await copy.work()
        stage.networks["ETH"].forced_states[tx_hash] = state
        await stage.finish(copy)
        assert (await stage.status(swap), stage.paid_out(swap)) == ("confirming", [])
        assert await stage.column("SELECT state FROM deposits") == [state.kind.value]

        del stage.networks["ETH"].forced_states[tx_hash]
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"


async def test_a_lagging_node_never_takes_confirmations_back(stage: Stage) -> None:
    swap = await stage.create()
    tx_hash = stage.deposit(swap)
    stage.networks["ETH"].mine(3)

    async with stage.copy() as copy:
        await copy.work()
        stage.networks["ETH"].forced_states[tx_hash] = TxState(TxKind.PENDING, 1)
        await copy.work()

    assert (await stage.read(swap))["confirmations"] == {"count": 3, "required": 6}
    assert (await stage.log(swap))[-1] == "confirmations 3 deposit 6"


async def test_a_deposit_that_cannot_be_checked_does_not_hold_back_the_others(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    unchecked, checked = await stage.create(), await stage.create()
    stage.deposit(unchecked)
    stage.deposit(checked)
    stage.networks["ETH"].mine(6)

    async def fail_once() -> None:
        network.before.clear()
        message = "the provider is down"
        raise ConnectionError(message)

    network.before["deposit_state"] = fail_once

    async with stage.copy(ETH=network) as copy:
        await copy.find_deposits()
        assert (await stage.status(unchecked), await stage.status(checked)) == ("confirming", "paying_out")

        await copy.find_deposits()
        assert await stage.status(unchecked) == "paying_out"


async def test_a_deposit_to_a_swap_created_during_the_read_is_found_by_the_next_one(stage: Stage) -> None:
    created: list[dict[str, str]] = []
    network = InterferingNetwork(stage.networks["ETH"])

    async def create_and_pay() -> None:
        if not created:
            created.append(await stage.create())
            stage.deposit(created[0])

    network.before["find_deposits"] = create_and_pay

    async with stage.copy(ETH=network) as copy:
        await copy.find_deposits()
        assert await stage.column("SELECT count(*) FROM deposits") == [0]
        await copy.find_deposits()

    assert await stage.status(created[0]) == "confirming"


@pytest.mark.parametrize("table", ["deposits", "events", "chain_state"])
async def test_a_crash_while_a_deposit_is_being_saved_loses_nothing(stage: Stage, table: str) -> None:
    swap = await stage.create()
    stage.deposit(swap)

    async with stage.copy() as copy:
        async with stage.crash_on_writing(table):
            with pytest.raises(asyncpg.RaiseError):
                await copy.find_deposits()

        saved = "SELECT count(*) FROM deposits UNION ALL SELECT count(*) FROM chain_state WHERE cursor IS NOT NULL"
        assert (await stage.status(swap), await stage.column(saved)) == ("waiting_deposit", [0, 0])

        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert stage.paid_out(swap) == ["0.194"]


async def test_a_restarted_network_that_forgot_its_history_still_finds_new_deposits(stage: Stage) -> None:
    async with stage.copy() as copy:
        stage.networks["ETH"].pay("somebody-else", Decimal(1))
        await copy.find_deposits()

        async with session(stage.database_url) as owner:
            await owner.execute("UPDATE chain_state SET cursor = 'another-network:99' WHERE asset = 'ETH'")

        swap = await stage.create()
        stage.deposit(swap)
        await copy.find_deposits()

    assert await stage.status(swap) == "confirming"
