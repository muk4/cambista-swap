import asyncio
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from failing_payments import HOUR, MINUTE, OTHER_ETH
from interfering_network import Crash, InterferingNetwork, crash, meeting
from swapping import ETH_TO_SOL, SOL_TO_ETH

from cambista.chains.base import TxKind
from cambista.config import OFFER, PAYMENT_LIMITS

if TYPE_CHECKING:
    from controlled_network import ControlledNetwork
    from stage import Copy, Stage

pytestmark = [pytest.mark.anyio, pytest.mark.both_modes]

OTHER_ADDRESSES = {"ETH": OTHER_ETH, "SOL": "Sysvar1111111111111111111111111111111111111"}
MOST_PASSES = 20


@dataclass(frozen=True)
class Way:
    deposit: str
    payout: str
    form: dict[str, str]
    wrong_amount: str

    def deposits(self, stage: Stage) -> ControlledNetwork:
        return stage.networks[self.deposit]

    def payouts(self, stage: Stage) -> ControlledNetwork:
        return stage.networks[self.payout]


ETH_IN = Way("ETH", "SOL", ETH_TO_SOL, "0.5")
SOL_IN = Way("SOL", "ETH", SOL_TO_ETH, "0.05")

both_ways = pytest.mark.parametrize("way", [ETH_IN, SOL_IN], ids=["ETH to SOL", "SOL to ETH"])


async def finish(stage: Stage, copy: Copy, swap: dict[str, str], *ends: str) -> None:
    for _ in range(MOST_PASSES):
        await copy.work()

        if await stage.status(swap) in ends:
            return

        for network in stage.networks.values():
            network.mine()

    pytest.fail(f"The swap stayed {await stage.status(swap)}")


async def get_to(stage: Stage, copy: Copy, swap: dict[str, str], status: str) -> None:
    for _ in range(MOST_PASSES):
        await copy.find_deposits(swap["deposit_asset"])

        if await stage.status(swap) == status:
            return

        stage.networks[swap["deposit_asset"]].mine()

    pytest.fail(f"The swap stayed {await stage.status(swap)}")


async def amounts(stage: Stage, asset: str, address: str) -> list[Decimal]:
    return list(stage.networks[asset].received(address).values())


async def assert_paid_out_once(stage: Stage, swap: dict[str, str]) -> None:
    shown = await stage.read(swap)
    assert (shown["status"], shown["reason"]) == ("completed", None)
    assert await amounts(stage, swap["payout_asset"], swap["payout_address"]) == [Decimal(str(shown["payout_amount"]))]
    assert list(stage.networks[swap["payout_asset"]].received(swap["payout_address"])) == await stage.tx_hashes()


@both_ways
async def test_a_correct_deposit_is_paid_out_in_the_other_coin(stage: Stage, way: Way) -> None:
    swap = await stage.create(**way.form)
    wallet = way.payouts(stage).held(way.payouts(stage).payout_address())

    async with stage.copy() as copy:
        await copy.work()
        assert await stage.status(swap) == "waiting_deposit"

        deposit = stage.deposit(swap)
        await finish(stage, copy, swap, "completed")

    await assert_paid_out_once(stage, swap)
    assert await stage.column("SELECT tx_hash FROM deposits") == [deposit]
    assert way.deposits(stage).held(swap["deposit_address"]) == Decimal(swap["deposit_amount"])

    paid = (await amounts(stage, way.payout, swap["payout_address"]))[0]
    assert way.payouts(stage).held(way.payouts(stage).payout_address()) < wallet - paid

    required = [OFFER.asset(asset).confirmations for asset in (way.deposit, way.payout)]
    log = await stage.log(swap)
    assert f"deposit_confirmed {required[0]} {required[0]}" in log
    assert log[-2:] == [f"payout_confirmed {required[1]} {required[1]}", "swap_completed"]


@both_ways
async def test_a_wrong_amount_goes_back_minus_the_fee_and_leaves_the_address_empty(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**way.form)
        stage.deposit(swap, way.wrong_amount)
        wallet = way.deposits(stage).held(way.deposits(stage).payout_address())
        await finish(stage, copy, swap, "refunded")

    [returned] = await amounts(stage, way.deposit, way.form["refund_address"])
    assert 0 < returned < Decimal(way.wrong_amount)
    assert (await stage.read(swap))["refund"] == {"received_amount": way.wrong_amount, "sent_amount": format(returned.normalize(), "f")}
    assert way.deposits(stage).held(swap["deposit_address"]) == 0
    assert way.deposits(stage).held(way.deposits(stage).payout_address()) == wallet
    assert await stage.column("SELECT kind || ' ' || status FROM payments") == ["refund confirmed"]


@both_ways
async def test_a_deposit_the_fee_takes_whole_is_not_sent_back(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**way.form)
        stage.deposit(swap, "0.000000001")
        await finish(stage, copy, swap, "failed")

    assert (await stage.read(swap))["reason"] == "below_fee"
    assert await stage.tx_hashes() == []


@both_ways
@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("call", ["sign", "broadcast", "tx_state"])
async def test_a_restart_around_any_call_never_pays_twice(stage: Stage, way: Way, moment: str, call: str) -> None:
    network = InterferingNetwork(way.payouts(stage))
    getattr(network, moment)[call] = crash

    async with stage.copy(**{way.payout: network}) as crashing:
        swap = await stage.create(**way.form)
        stage.deposit(swap)
        await get_to(stage, crashing, swap, "paying_out")

        with pytest.raises(Crash):
            await finish(stage, crashing, swap, "completed")

    saved = await stage.tx_hashes()

    async with stage.copy() as restarted:
        await finish(stage, restarted, swap, "completed")

    await assert_paid_out_once(stage, swap)
    assert (await stage.tx_hashes())[: len(saved)] == saved


@both_ways
async def test_two_copies_signing_at_once_pay_once(stage: Stage, way: Way) -> None:
    first, second = InterferingNetwork(way.payouts(stage)), InterferingNetwork(way.payouts(stage))
    first.after["sign"] = second.after["sign"] = meeting(2)

    async with stage.copy(**{way.payout: first}) as old, stage.copy(**{way.payout: second}) as new:
        swap = await stage.create(**way.form)
        stage.deposit(swap)
        await get_to(stage, old, swap, "paying_out")
        await asyncio.gather(old.pay_out(way.payout), new.pay_out(way.payout))
        assert (first.calls.count("sign"), second.calls.count("sign")) == (1, 1)
        assert first.calls.count("broadcast") + second.calls.count("broadcast") == 1

        await finish(stage, new, swap, "completed")

    await assert_paid_out_once(stage, swap)


@both_ways
async def test_payouts_of_two_swaps_go_one_after_the_other_also_when_the_node_is_behind(stage: Stage, way: Way) -> None:
    network = way.payouts(stage)

    async with stage.copy() as copy:
        first = await stage.create(**way.form)
        second = await stage.create(**{**way.form, "payout_address": OTHER_ADDRESSES[way.payout]})

        for swap in (first, second):
            stage.deposit(swap)
            await get_to(stage, copy, swap, "paying_out")

        await copy.pay_out(way.payout)
        assert len(await stage.tx_hashes()) == 1

        network.mine()
        network.fall_behind()
        network.mine(2)

        for _ in range(3):
            await copy.pay_out(way.payout)

        network.catch_up()
        await finish(stage, copy, second, "completed")
        await finish(stage, copy, first, "completed")

    assert await stage.column("SELECT DISTINCT state FROM payment_txs") == ["confirmed"]
    assert [len(await amounts(stage, way.payout, swap["payout_address"])) for swap in (first, second)] == [1, 1]
    assert len(await stage.tx_hashes()) == 2


@both_ways
async def test_a_dropped_transaction_is_sent_again_unchanged(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**way.form)
        stage.deposit(swap)
        await get_to(stage, copy, swap, "paying_out")
        await copy.pay_out(way.payout)
        way.payouts(stage).forget(str((await stage.tx_hashes())[0]))
        assert await amounts(stage, way.payout, swap["payout_address"]) == []

        await finish(stage, copy, swap, "completed")

    await assert_paid_out_once(stage, swap)


@both_ways
async def test_an_address_that_takes_no_transfers_fails_after_the_retries_and_holds_nobody_back(stage: Stage, way: Way) -> None:
    refusing = OTHER_ADDRESSES[way.payout]
    way.payouts(stage).refused_addresses.add(refusing)

    async with stage.copy() as copy:
        failing = await stage.create(**{**way.form, "payout_address": refusing})
        good = await stage.create(**way.form)

        for swap in (failing, good):
            stage.deposit(swap)
            await get_to(stage, copy, swap, "paying_out")

        await finish(stage, copy, good, "completed")

        for wait in PAYMENT_LIMITS.retry_waits_seconds:
            assert await stage.status(failing) == "paying_out"
            stage.clock.advance(wait)
            await copy.pay_out(way.payout)

    assert (await stage.read(failing))["reason"] == "payment_failed"
    assert (await stage.status(failing), await amounts(stage, way.payout, refusing)) == ("failed", [])
    await assert_paid_out_once(stage, good)


@both_ways
async def test_an_hour_without_a_block_fails_the_swap_and_its_transaction_is_not_sent_again(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**way.form)
        stage.deposit(swap)
        await get_to(stage, copy, swap, "paying_out")

        for _ in range(HOUR // MINUTE + 2):
            await copy.pay_out(way.payout)
            stage.clock.advance(MINUTE)

        assert await stage.status(swap) == "failed"
        way.payouts(stage).forget(str((await stage.tx_hashes())[0]))

        for _ in range(3):
            await copy.pay_out(way.payout)

    assert await amounts(stage, way.payout, swap["payout_address"]) == []
    assert (len(await stage.tx_hashes()), await stage.column("SELECT state FROM payment_txs")) == (1, [TxKind.UNKNOWN])
