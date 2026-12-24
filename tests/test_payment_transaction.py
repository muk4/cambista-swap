from typing import TYPE_CHECKING

import pytest

from cambista.chains.base import TxKind, TxState

if TYPE_CHECKING:
    from stage import Stage

pytestmark = pytest.mark.anyio


async def shown(stage: Stage, swap: dict[str, str]) -> tuple[object, object]:
    body = await stage.read(swap)

    return body["status"], body["payment_tx_hash"]


async def test_the_payout_is_named_only_once_the_network_has_confirmed_it(stage: Stage) -> None:
    swap = await stage.create()

    async with stage.copy() as copy:
        await stage.queue_and_sign(copy, swap)
        [payout] = await stage.tx_hashes()
        assert await shown(stage, swap) == ("paying_out", None)

        await stage.finish(copy)
        assert await shown(stage, swap) == ("completed", payout)

        stage.deposit(swap, "0.02")
        await stage.finish(copy)

    assert len(await stage.tx_hashes()) == 2
    assert await shown(stage, swap) == ("completed", payout)


async def test_the_refund_is_named_only_once_the_network_has_confirmed_it(stage: Stage) -> None:
    swap = await stage.create()

    async with stage.copy() as copy:
        await stage.queue_and_sign(copy, swap, "0.5")
        [refund] = await stage.tx_hashes()
        assert await shown(stage, swap) == ("refunding", None)

        await stage.finish(copy)

    assert await shown(stage, swap) == ("refunded", refund)


async def test_a_payout_that_failed_is_not_named(stage: Stage) -> None:
    swap = await stage.create()

    async with stage.copy() as copy:
        await stage.queue_and_sign(copy, swap)
        [payout] = await stage.tx_hashes()
        stage.networks["SOL"].forced_states[str(payout)] = TxState(TxKind.REVERTED)
        await copy.work()

    assert await shown(stage, swap) == ("failed", None)


async def test_an_expired_swap_names_no_transaction(stage: Stage) -> None:
    swap = await stage.create()

    async with stage.copy() as copy:
        stage.clock.advance(7201)
        await copy.work()

    assert await shown(stage, swap) == ("expired", None)
