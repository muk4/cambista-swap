from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import COLLECTIONS, DAY, bring_back, collected, collection_sent, lose_a_further_deposit, signed_collections, wait_until_given_up
from failing_payments import HOUR, MINUTE, force, let_time_pass
from vanishing_deposits import PAYMENTS

from cambista.chains.base import Transfer, TxKind
from cambista.config import COLLECTION_LIMITS

if TYPE_CHECKING:
    from interfering_network import InterferingNetwork
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

COLLECTED = Decimal("0.0099")


async def replace_like_the_owner(stage: Stage, tx_hash: str) -> None:
    network = stage.networks["ETH"]
    [index] = await stage.column("SELECT deposit_index FROM swaps")
    assert isinstance(index, int)
    network.forget(tx_hash)
    force(stage, tx_hash, TxKind.DEAD)
    await network.broadcast(await network.sign(Transfer(index, network.payout_address(), Decimal("0.01"))))
    network.mine(6)


async def pass_the_days_of_every_try(stage: Stage, copy: Copy) -> None:
    for _ in range(COLLECTION_LIMITS.tries + 1):
        stage.clock.advance(DAY)
        await stage.finish(copy)


async def test_a_deposit_that_comes_back_after_the_owner_replaced_the_collection_goes_back_whole(stage: Stage, copy: Copy) -> None:
    swap, lost = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    await copy.pay_out("ETH")
    [*_, tx_hash] = await stage.tx_hashes()
    await replace_like_the_owner(stage, str(tx_hash))
    await copy.pay_out("ETH")
    assert (await stage.column(COLLECTIONS), collected(stage)) == (["failed"], [COLLECTED])

    stage.clock.advance(DAY - MINUTE)
    await copy.find_deposits()
    stage.networks["ETH"].bring_back(lost)
    stage.networks["ETH"].mine(6)
    stage.clock.advance(MINUTE)
    await copy.work()
    stage.clock.advance(HOUR)
    await stage.finish(copy)

    assert (stage.refunded(swap), collected(stage)) == (["0.2999"], [COLLECTED])
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep failed", "refund confirmed"]


async def test_money_that_comes_after_the_owner_replaced_the_collection_stays(stage: Stage, copy: Copy) -> None:
    swap, tx_hash = await collection_sent(stage, copy)
    await replace_like_the_owner(stage, tx_hash)
    await copy.pay_out("ETH")
    stage.deposit(swap, "0.3")
    await pass_the_days_of_every_try(stage, copy)

    assert (collected(stage), stage.networks["ETH"].held(swap["deposit_address"])) == ([COLLECTED], Decimal("0.3"))


@pytest.mark.parametrize("kind", [TxKind.DEAD, TxKind.REVERTED])
async def test_an_address_is_not_collected_again_once_a_transaction_was_signed(
    stage: Stage, copy: Copy, eth: InterferingNetwork, kind: TxKind
) -> None:
    swap, tx_hash = await collection_sent(stage, copy)
    shown = await stage.read(swap), await stage.log(swap)
    stage.networks["ETH"].forget(tx_hash)
    force(stage, tx_hash, kind)
    await pass_the_days_of_every_try(stage, copy)

    assert (await stage.column(COLLECTIONS), signed_collections(stage, eth)) == (["failed"], 1)
    assert ({**await stage.read(swap), "seconds_left": shown[0]["seconds_left"]}, await stage.log(swap)) == shown


@pytest.mark.parametrize("kind", [TxKind.UNKNOWN, TxKind.PENDING])
async def test_a_refund_never_leaves_beside_a_sent_collection(stage: Stage, copy: Copy, kind: TxKind) -> None:
    _, lost = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    await copy.pay_out("ETH")
    [*_, tx_hash] = await stage.tx_hashes()
    force(stage, str(tx_hash), kind)
    stage.networks["ETH"].bring_back(lost)
    force(stage, lost, TxKind.CONFIRMED, 6)
    stage.clock.advance(HOUR)
    await copy.find_deposits()
    await let_time_pass(stage, copy, 5 * MINUTE)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep sent", "refund queued"]

    force(stage, str(tx_hash), TxKind.CONFIRMED, 6)
    await let_time_pass(stage, copy, 2 * MINUTE)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep confirmed", "refund sent"]


@pytest.mark.parametrize("ending", [TxKind.UNKNOWN, TxKind.PENDING, TxKind.CONFIRMED])
async def test_a_collection_that_can_still_go_through_is_never_signed_again(
    stage: Stage, copy: Copy, eth: InterferingNetwork, ending: TxKind
) -> None:
    swap, tx_hash = await collection_sent(stage, copy)
    force(stage, tx_hash, TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    assert (await stage.column(COLLECTIONS), await stage.status(swap)) == (["failed"], "completed")

    force(stage, tx_hash, ending, 6 if ending is TxKind.CONFIRMED else 0)

    for _ in range(4):
        stage.clock.advance(DAY)
        await copy.work()

    assert (await stage.column(COLLECTIONS), signed_collections(stage, eth)) == (["failed"], 1)

    force(stage, tx_hash, TxKind.DEAD)
    stage.clock.advance(DAY)
    await copy.work()
    await copy.work()
    assert signed_collections(stage, eth) == 1


async def test_a_given_up_collection_is_asked_about_only_now_and_then(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    _, tx_hash = await collection_sent(stage, copy)
    force(stage, tx_hash, TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    eth.calls.clear()
    await let_time_pass(stage, copy, HOUR)

    assert eth.calls.count("tx_state") == HOUR // COLLECTION_LIMITS.given_up_check_seconds


async def test_a_refund_never_leaves_beside_a_given_up_collection(stage: Stage, copy: Copy) -> None:
    _, lost = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    await copy.pay_out("ETH")
    [*_, tx_hash] = await stage.tx_hashes()
    force(stage, str(tx_hash), TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    bring_back(stage, lost)
    await copy.find_deposits()
    await let_time_pass(stage, copy, 20 * MINUTE)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep failed", "refund queued"]

    force(stage, str(tx_hash), TxKind.DEAD)
    await let_time_pass(stage, copy, 20 * MINUTE)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep failed", "refund sent"]
