import asyncio
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import MARGIN, WATCH
from failing_payments import MINUTE, OTHER_ETH
from interfering_network import Crash, InterferingNetwork, crash, signing_together
from local_solana import LocalSolana
from swapping import BTC_TO_ETH, ETH_TO_BTC, ETH_TO_SOL, PAYOUT_SOL, SOL_TO_ETH

from cambista.chains.base import TxKind
from cambista.config import DEPOSIT_LIMITS, OFFER, PAYMENT_LIMITS, Config

if TYPE_CHECKING:
    from controlled_network import ControlledNetwork
    from stage import Copy, Stage

pytestmark = [pytest.mark.anyio, pytest.mark.both_modes]

OTHER_ADDRESSES = {"ETH": OTHER_ETH, "SOL": "5F86TNSTre3CYwZd1wELsGQGhqG2HkN3d8zxhbyBSnzm", "BTC": "2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc"}
MOST_PASSES = 20


@dataclass(frozen=True)
class Way:
    deposit: str
    payout: str
    form: dict[str, str]
    wrong_amount: str
    dust: str

    def deposits(self, stage: Stage) -> ControlledNetwork:
        return stage.networks[self.deposit]

    def payouts(self, stage: Stage) -> ControlledNetwork:
        return stage.networks[self.payout]


ETH_IN = Way("ETH", "SOL", ETH_TO_SOL, "0.5", "0.000000001")
SOL_IN = Way("SOL", "ETH", SOL_TO_ETH, "0.05", "0.000000001")
TO_BTC = Way("ETH", "BTC", {**ETH_TO_SOL, **ETH_TO_BTC}, "0.5", "0.000000001")
BTC_IN = Way("BTC", "ETH", BTC_TO_ETH, "0.0005", "0.000005")
SOL_FOR_BTC = Way("SOL", "BTC", {**SOL_TO_ETH, **ETH_TO_BTC}, "0.05", "0.000000001")
BTC_FOR_SOL = Way("BTC", "SOL", {**BTC_TO_ETH, "payout_asset": "SOL", "payout_address": PAYOUT_SOL}, "0.0005", "0.000005")

both_ways = pytest.mark.parametrize("way", [ETH_IN, SOL_IN, TO_BTC, BTC_IN], ids=["ETH to SOL", "SOL to ETH", "ETH to BTC", "BTC to ETH"])
all_pairs = pytest.mark.parametrize(
    "way", [ETH_IN, SOL_IN, TO_BTC, BTC_IN, SOL_FOR_BTC, BTC_FOR_SOL], ids=lambda way: f"{way.deposit} to {way.payout}"
)


async def finish(stage: Stage, copy: Copy, swap: dict[str, str], end: str, payments: int = 0) -> None:
    for _ in range(MOST_PASSES):
        await copy.work()
        confirmed = await stage.column("SELECT id FROM payments WHERE status = 'confirmed'")

        if await stage.status(swap) == end and len(confirmed) >= payments:
            return

        for network in stage.networks.values():
            network.mine()

    pytest.fail(f"The swap stayed {await stage.status(swap)}")


async def queue_payout(stage: Stage, copy: Copy, way: Way, **changes: str) -> dict[str, str]:
    swap = await stage.create(**{**way.form, **changes})
    stage.deposit(swap)

    for _ in range(MOST_PASSES):
        await copy.find_deposits(swap["deposit_asset"])

        if await stage.status(swap) == "paying_out":
            return swap

        stage.networks[swap["deposit_asset"]].mine()

    pytest.fail(f"The swap stayed {await stage.status(swap)}")


async def send_payout(stage: Stage, copy: Copy, way: Way) -> dict[str, str]:
    swap = await queue_payout(stage, copy, way)
    await copy.pay_out(way.payout)

    return swap


async def amounts(stage: Stage, asset: str, address: str) -> list[Decimal]:
    return list(stage.networks[asset].received(address).values())


async def assert_paid_out_once(stage: Stage, swap: dict[str, str]) -> None:
    shown = await stage.read(swap)
    assert (shown["status"], shown["reason"]) == ("completed", None)
    assert await amounts(stage, swap["payout_asset"], swap["payout_address"]) == [Decimal(str(shown["payout_amount"]))]
    assert list(stage.networks[swap["payout_asset"]].received(swap["payout_address"])) == await stage.tx_hashes()


@all_pairs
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
async def test_a_deposit_after_the_swap_expired_goes_back_once(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**way.form)
        await copy.work()
        stage.clock.advance(Config.deposit_window_seconds)
        await copy.work()
        assert await stage.status(swap) == "expired"

        stage.deposit(swap)
        await finish(stage, copy, swap, "refunded")

    shown = await stage.read(swap)
    [returned] = await amounts(stage, way.deposit, way.form["refund_address"])
    assert shown["reason"] == "late_deposit"
    assert shown["refund"] == {"received_amount": swap["deposit_amount"], "sent_amount": format(returned.normalize(), "f")}
    assert 0 < returned < Decimal(swap["deposit_amount"])
    assert way.deposits(stage).held(swap["deposit_address"]) == 0
    assert await amounts(stage, way.payout, swap["payout_address"]) == []
    assert await stage.column("SELECT kind || ' ' || status FROM payments") == ["refund confirmed"]


@both_ways
async def test_a_further_deposit_during_the_payout_goes_back_and_leaves_the_payout_alone(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await send_payout(stage, copy, way)
        stage.deposit(swap, way.wrong_amount)
        way.deposits(stage).mine()
        await copy.find_deposits(way.deposit)
        assert (await stage.status(swap), len(await stage.column("SELECT id FROM deposits"))) == ("paying_out", 2)

        await finish(stage, copy, swap, "completed", payments=2)

    shown = await stage.read(swap)
    [returned] = await amounts(stage, way.deposit, way.form["refund_address"])
    assert 0 < returned < Decimal(way.wrong_amount)
    assert await amounts(stage, way.payout, swap["payout_address"]) == [Decimal(str(shown["payout_amount"]))]
    assert way.deposits(stage).held(swap["deposit_address"]) == Decimal(swap["deposit_amount"])
    assert await stage.column("SELECT kind || ' ' || status FROM payments ORDER BY kind") == ["payout confirmed", "refund confirmed"]
    assert len(await stage.tx_hashes()) == 2


@both_ways
async def test_a_deposit_the_fee_takes_whole_is_not_sent_back(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**way.form)
        stage.deposit(swap, way.dust)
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
        swap = await queue_payout(stage, crashing, way)

        with pytest.raises(Crash):
            await finish(stage, crashing, swap, "completed")

    saved = await stage.tx_hashes()

    async with stage.copy() as restarted:
        await finish(stage, restarted, swap, "completed")

    await assert_paid_out_once(stage, swap)
    assert (await stage.tx_hashes())[: len(saved)] == saved


@both_ways
async def test_two_copies_signing_at_once_pay_once(stage: Stage, way: Way) -> None:
    first, second = signing_together(way.payouts(stage))

    async with stage.copy(**{way.payout: first}) as old, stage.copy(**{way.payout: second}) as new:
        swap = await queue_payout(stage, old, way)
        await asyncio.gather(old.pay_out(way.payout), new.pay_out(way.payout))
        signed, sent = ([network.calls.count(call) for network in (first, second)] for call in ("sign", "broadcast"))
        assert (signed, sorted(sent)) == ([1, 1], [0, 1])

        await finish(stage, new, swap, "completed")

    await assert_paid_out_once(stage, swap)


@both_ways
async def test_payouts_of_two_swaps_go_one_after_the_other_also_when_the_node_is_behind(stage: Stage, way: Way) -> None:
    network = way.payouts(stage)

    async with stage.copy() as copy:
        first = await queue_payout(stage, copy, way)
        second = await queue_payout(stage, copy, way, payout_address=OTHER_ADDRESSES[way.payout])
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
        swap = await send_payout(stage, copy, way)
        way.payouts(stage).forget(str((await stage.tx_hashes())[0]))
        assert await amounts(stage, way.payout, swap["payout_address"]) == []

        await finish(stage, copy, swap, "completed")

    await assert_paid_out_once(stage, swap)


@both_ways
async def test_an_address_that_takes_no_transfers_fails_after_the_retries_and_holds_nobody_back(stage: Stage, way: Way) -> None:
    refusing = OTHER_ADDRESSES[way.payout]
    way.payouts(stage).refused_addresses.add(refusing)

    async with stage.copy() as copy:
        failing = await queue_payout(stage, copy, way, payout_address=refusing)
        good = await queue_payout(stage, copy, way)
        await finish(stage, copy, good, "completed")

        for wait in PAYMENT_LIMITS.retry_waits_seconds:
            assert await stage.status(failing) == "paying_out"
            stage.clock.advance(wait)
            await copy.pay_out(way.payout)

    assert (await stage.read(failing))["reason"] == "payment_failed"
    assert (await stage.status(failing), await amounts(stage, way.payout, refusing)) == ("failed", [])
    await assert_paid_out_once(stage, good)


@both_ways
async def test_too_long_without_a_block_fails_the_swap_and_its_transaction_is_not_sent_again(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap = await queue_payout(stage, copy, way)

        for _ in range(round(stage.config.payment_limits_of(way.payout).confirm_seconds / MINUTE) + 2):
            await copy.pay_out(way.payout)
            stage.clock.advance(MINUTE)

        assert await stage.status(swap) == "failed"
        way.payouts(stage).forget(str((await stage.tx_hashes())[0]))

        for _ in range(3):
            await copy.pay_out(way.payout)

    assert await amounts(stage, way.payout, swap["payout_address"]) == []
    assert (len(await stage.tx_hashes()), await stage.column("SELECT state FROM payment_txs")) == (1, [TxKind.UNKNOWN])


async def lose_the_deposit(stage: Stage, copy: Copy, way: Way) -> tuple[dict[str, str], str]:
    if isinstance(way.deposits(stage), LocalSolana):
        pytest.skip("Solana shows a deposit when it is finalized, so it cannot vanish")

    swap = await stage.create(**way.form)
    deposit = stage.deposit(swap)

    for _ in range(MOST_PASSES):
        await copy.find_deposits(way.deposit)

        if await stage.status(swap) == "confirming":
            way.deposits(stage).forget(deposit)
            await copy.find_deposits(way.deposit)
            stage.clock.advance(DEPOSIT_LIMITS.gone_seconds)
            return swap, deposit

        way.deposits(stage).mine()

    pytest.fail(f"The swap stayed {await stage.status(swap)}")


@both_ways
async def test_the_next_deposit_takes_the_place_of_a_vanished_one_that_goes_back_when_it_returns(stage: Stage, way: Way) -> None:
    async with stage.copy() as copy:
        swap, lost = await lose_the_deposit(stage, copy, way)
        await copy.work()
        assert (await stage.status(swap), way.deposits(stage).held(swap["deposit_address"])) == ("confirming", 0)

        stage.deposit(swap)
        await finish(stage, copy, swap, "completed")
        assert await stage.column("SELECT is_main FROM deposits ORDER BY id") == [False, True]
        await assert_paid_out_once(stage, swap)

        way.deposits(stage).bring_back(lost)
        await finish(stage, copy, swap, "completed", payments=2)

    [returned] = await amounts(stage, way.deposit, way.form["refund_address"])
    assert 0 < returned < Decimal(swap["deposit_amount"])
    assert len(await amounts(stage, way.payout, swap["payout_address"])) == 1
    assert way.deposits(stage).held(swap["deposit_address"]) == Decimal(swap["deposit_amount"])
    assert len(await stage.tx_hashes()) == 2


@both_ways
async def test_a_vanished_deposit_that_nothing_replaces_fails_the_swap_after_24_hours_and_stays_when_it_returns(stage: Stage, way: Way) -> None:
    limits = replace(DEPOSIT_LIMITS, counted_silence_seconds=DEPOSIT_LIMITS.confirm_seconds)

    async with stage.copy(replace(stage.config, deposit_limits=limits)) as copy:
        swap, lost = await lose_the_deposit(stage, copy, way)
        way.deposits(stage).mine(3)
        stage.clock.advance(limits.confirm_seconds - limits.gone_seconds - 1)
        await copy.work()
        assert await stage.status(swap) == "confirming"

        stage.clock.advance(1)
        await copy.work()
        assert ((await stage.read(swap))["reason"], await stage.status(swap)) == ("no_confirmations", "failed")

        way.deposits(stage).bring_back(lost)

        for _ in range(3):
            way.deposits(stage).mine(3)
            await copy.work()

    assert await stage.column("SELECT id FROM payments") == []
    assert way.deposits(stage).held(swap["deposit_address"]) == Decimal(swap["deposit_amount"])


@both_ways
async def test_a_deposit_just_before_the_end_of_watching_goes_back_and_the_rest_is_collected_once(stage: Stage, way: Way) -> None:
    network = way.deposits(stage)

    async with stage.copy() as copy:
        swap = await send_payout(stage, copy, way)
        await finish(stage, copy, swap, "completed")
        await copy.find_deposits(way.deposit)
        stage.clock.advance(WATCH - 1)
        stage.deposit(swap, way.wrong_amount)
        network.mine()
        stage.clock.advance(MARGIN + 2)
        await finish(stage, copy, swap, "completed", payments=3)
        stage.clock.advance(WATCH)

        for _ in range(3):
            await copy.work()
            network.mine()

    [returned] = await amounts(stage, way.deposit, way.form["refund_address"])
    [collected] = await amounts(stage, way.deposit, network.payout_address())
    assert 0 < returned < Decimal(way.wrong_amount)
    assert 0 < collected < Decimal(swap["deposit_amount"])
    assert network.held(swap["deposit_address"]) == 0
    assert await stage.column("SELECT kind || ' ' || status FROM payments ORDER BY id") == ["payout confirmed", "refund confirmed", "sweep confirmed"]
