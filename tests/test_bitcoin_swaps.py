from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from failing_payments import HOUR, MINUTE
from local_bitcoin import bitcoin_of
from swapping import BTC_TO_ETH, SOME_BTC
from test_scenarios import BTC_IN, MOST_PASSES, TO_BTC, assert_paid_out_once, finish, queue_payout, send_payout

from cambista.chains.base import TxKind
from cambista.chains.btc.replacement import BitcoinReplacement
from cambista.config import DEPOSIT_LIMITS

if TYPE_CHECKING:
    from local_bitcoin import LocalBitcoin
    from stage import Copy, Stage

pytestmark = [pytest.mark.anyio, pytest.mark.local_only]

AMOUNT = Decimal(BTC_TO_ETH["amount"])
WRONG = Decimal("0.0005")
SOMEBODY_ELSE = "2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc"
LOW_FEE = Decimal("0.000005")
HIGH_FEE = Decimal("0.00005")
MAIN = "SELECT is_main FROM deposits ORDER BY id"
PAYMENTS = "SELECT kind || ' ' || status FROM payments ORDER BY id"
REFUND_SPENDS = "SELECT chain_data ->> 'spends' FROM payment_txs JOIN payments ON payments.id = payment_id WHERE kind = 'refund'"


def bitcoin(stage: Stage) -> LocalBitcoin:
    return bitcoin_of(stage.networks)


async def seen_deposit(stage: Stage, copy: Copy) -> tuple[dict[str, str], str]:
    swap = await stage.create(**BTC_TO_ETH)
    deposit = stage.deposit(swap)
    await copy.find_deposits("BTC")

    return swap, deposit


async def look_until_the_old_one_is_gone(stage: Stage, copy: Copy) -> None:
    for _ in range(2):
        await copy.find_deposits("BTC")
        stage.clock.advance(DEPOSIT_LIMITS.gone_seconds)


@pytest.mark.parametrize("is_seen", [True, False], ids=["after it was seen", "before it was seen"])
@pytest.mark.parametrize("is_cancelled", [False, True], ids=["a higher fee", "cancelled and paid again"])
async def test_a_deposit_with_a_raised_fee_or_paid_again_completes_the_swap(stage: Stage, *, is_seen: bool, is_cancelled: bool) -> None:
    node = bitcoin(stage).node

    async with stage.copy() as copy:
        swap = await stage.create(**BTC_TO_ETH)
        address, coin = swap["deposit_address"], node.free_coin()
        node.pay_outputs([(address, AMOUNT)], [coin], LOW_FEE)

        if is_seen:
            await copy.find_deposits("BTC")
            assert await stage.status(swap) == "confirming"

        new = node.pay_outputs([(SOMEBODY_ELSE if is_cancelled else address, AMOUNT)], [coin], HIGH_FEE)
        new = node.pay({address: AMOUNT}) if is_cancelled else new
        await look_until_the_old_one_is_gone(stage, copy)
        await finish(stage, copy, swap, "completed")

    assert await stage.column("SELECT tx_hash FROM deposits WHERE is_main") == [new]
    assert await stage.column(MAIN) == ([False, True] if is_seen else [True])
    assert await stage.column(PAYMENTS) == ["payout confirmed"]
    await assert_paid_out_once(stage, swap)


async def test_a_deposit_replaced_by_another_amount_is_judged_by_the_new_one(stage: Stage) -> None:
    node = bitcoin(stage).node

    async with stage.copy() as copy:
        swap = await stage.create(**BTC_TO_ETH)
        coin = node.free_coin()
        node.pay_outputs([(swap["deposit_address"], AMOUNT)], [coin], LOW_FEE)
        await copy.find_deposits("BTC")
        node.pay_outputs([(swap["deposit_address"], WRONG)], [coin], HIGH_FEE)
        await look_until_the_old_one_is_gone(stage, copy)
        await finish(stage, copy, swap, "refunded")

    assert await stage.column(PAYMENTS) == ["refund confirmed"]
    assert bitcoin(stage).held(swap["deposit_address"]) == 0
    assert (await stage.read(swap))["reason"] == "wrong_amount"


async def test_one_transaction_pays_two_swaps_and_twice_the_same_address(stage: Stage) -> None:
    async with stage.copy() as copy:
        first, second, wrong = [await stage.create(**BTC_TO_ETH) for _ in range(3)]
        outputs = [
            (first["deposit_address"], AMOUNT),
            (second["deposit_address"], AMOUNT / 2),
            (wrong["deposit_address"], WRONG),
            (second["deposit_address"], AMOUNT / 2),
        ]
        tx_hash = bitcoin(stage).node.pay_outputs(outputs, [bitcoin(stage).node.free_coin()], LOW_FEE)
        await finish(stage, copy, first, "completed", payments=3)

    assert [await stage.status(swap) for swap in (first, second, wrong)] == ["completed", "completed", "refunded"]
    assert await stage.column("SELECT tx_hash FROM deposits") == [tx_hash] * 3
    assert [bitcoin(stage).held(swap["deposit_address"]) for swap in (first, second, wrong)] == [AMOUNT, AMOUNT, 0]


async def test_every_transfer_from_a_deposit_address_spends_its_own_deposit(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, main = await seen_deposit(stage, copy)
        others = [stage.deposit(swap) for _ in range(2)]
        await finish(stage, copy, swap, "completed", payments=3)
        spent = await stage.column(REFUND_SPENDS)

        assert sorted(str(coin).partition(":")[0] for coin in spent) == sorted(others)
        assert bitcoin(stage).unspent(swap["deposit_address"]) == {main}


async def test_a_deposit_that_vanishes_after_the_payout_is_not_paid_out_again(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**BTC_TO_ETH)
        deposit = stage.deposit(swap)
        await finish(stage, copy, swap, "completed")
        bitcoin(stage).forget(deposit)

        for is_back in (False, True):
            if is_back:
                bitcoin(stage).bring_back(deposit)

            for _ in range(3):
                bitcoin(stage).mine()
                stage.clock.advance(MINUTE)
                await copy.work()

    assert await stage.column(PAYMENTS) == ["payout confirmed"]
    await assert_paid_out_once(stage, swap)


async def test_a_reorganised_deposit_that_waits_again_is_paid_out_once(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap, deposit = await seen_deposit(stage, copy)
        bitcoin(stage).mine()
        bitcoin(stage).reorganise(deposit)
        await copy.find_deposits("BTC")
        assert await stage.status(swap) == "confirming"

        await finish(stage, copy, swap, "completed")

    await assert_paid_out_once(stage, swap)


async def test_a_refund_waits_until_its_reorganised_deposit_is_in_a_block_again(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**BTC_TO_ETH)
        deposit = stage.deposit(swap, str(WRONG))
        bitcoin(stage).mine()
        await copy.find_deposits("BTC")
        assert await stage.column(PAYMENTS) == ["refund queued"]

        bitcoin(stage).reorganise(deposit)
        await copy.pay_out("BTC")
        assert await stage.column(PAYMENTS) == ["refund queued"]
        assert await stage.column("SELECT attempts FROM payments") == [0]

        await finish(stage, copy, swap, "refunded")

    assert len(await stage.tx_hashes()) == 1


async def test_payouts_go_one_a_block_and_the_time_in_the_queue_fails_none(stage: Stage) -> None:
    async with stage.copy() as copy:
        swaps = [await queue_payout(stage, copy, TO_BTC) for _ in range(3)]

        for sent in range(1, len(swaps) + 1):
            for _ in range(5):
                await copy.pay_out("BTC")
                stage.clock.advance(10 * MINUTE)

            assert len(await stage.tx_hashes()) == sent
            bitcoin(stage).mine()

        await copy.pay_out("BTC")

    assert [await stage.status(swap) for swap in swaps] == ["completed"] * 3
    assert len(bitcoin(stage).received(SOME_BTC)) == 3


async def test_no_payout_is_signed_on_a_view_from_before_the_earlier_ones(stage: Stage) -> None:
    before = bitcoin(stage).stand_in.now()

    async with stage.copy() as copy:
        for _ in range(2):
            await finish(stage, copy, await queue_payout(stage, copy, TO_BTC), "completed")

        waiting = await queue_payout(stage, copy, TO_BTC, payout_address=SOMEBODY_ELSE)
        bitcoin(stage).stand_in.frozen = before
        await copy.pay_out("BTC")
        assert await stage.column("SELECT status || ' ' || attempts FROM payments ORDER BY id DESC LIMIT 1") == ["queued 0"]

        bitcoin(stage).catch_up()
        await finish(stage, copy, waiting, "completed")


async def test_the_owner_replaces_a_stuck_payout_and_the_queue_moves_on(stage: Stage) -> None:
    network = bitcoin(stage)
    replacing = BitcoinReplacement(network.provider, network.payout_keys, None, network.settings)

    async with stage.copy() as copy:
        failed = await send_payout(stage, copy, TO_BTC)
        waiting = await queue_payout(stage, copy, TO_BTC, payout_address=SOMEBODY_ELSE)

        for _ in range(3 * HOUR // MINUTE + 2):
            await copy.pay_out("BTC")
            stage.clock.advance(MINUTE)

        [stuck] = await stage.tx_hashes()
        assert await stage.status(failed) == "failed"
        assert "QUEUE_STUCK BTC" in (await stage.client.get("/health")).text

        ready = await replacing.prepare(str(stuck))
        await replacing.send(ready)
        await finish(stage, copy, waiting, "completed")

    assert list(network.received(SOME_BTC)) == [ready.tx.tx_hash]
    assert await stage.column("SELECT state FROM payment_txs ORDER BY id") == [TxKind.DEAD, TxKind.CONFIRMED]


async def test_a_new_copy_after_a_crash_carries_on_with_a_deposit_in_the_middle(stage: Stage) -> None:
    swap = await stage.create(**BTC_TO_ETH)
    stage.deposit(swap)

    for _ in range(MOST_PASSES):
        async with stage.copy() as copy:
            await copy.work()

        if await stage.status(swap) == "completed":
            break

        for network in stage.networks.values():
            network.mine()

    await assert_paid_out_once(stage, swap)
    assert BTC_IN.payouts(stage).received(swap["payout_address"])
