from typing import TYPE_CHECKING

import pytest
from deposit_steps import CONFIRMING, PAYING_OUT, PAYOUT_SENT, SECOND_REFUND_QUEUED, advance_to, swap_at
from failing_payments import HOUR, MINUTE, BreakingNetwork, breaking, failing, force, let_time_pass, wait_out
from swapping import REFUND_ETH

from cambista.chains.base import ProviderUnavailableError, RejectedError, TxKind, TxState
from cambista.config import PAYMENT_LIMITS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

GIVEN_UP = "error refund payment_failed"
FURTHER = """
    SELECT payments.status || ' ' || payments.attempts FROM payments JOIN deposits ON deposits.id = payments.deposit_id
    WHERE NOT deposits.is_main
"""
FURTHER_TX = """
    SELECT payments.status || ' ' || payment_txs.state FROM payments JOIN deposits ON deposits.id = payments.deposit_id
    JOIN payment_txs ON payment_txs.payment_id = payments.id WHERE NOT deposits.is_main
"""
MOMENTS = {
    "paying out": (PAYING_OUT, "paying_out", "completed"),
    "payout sent": (PAYOUT_SENT, "paying_out", "completed"),
    "completed": ([*CONFIRMING, "end"], "completed", "completed"),
    "refunded": (["wrong", "end"], "refunded", "refunded"),
}


async def last_tx(stage: Stage) -> str:
    return str((await stage.tx_hashes())[-1])


async def is_answered(stage: Stage, copy: Copy, kind: TxKind, confirmations: int = 0) -> None:
    await copy.pay_out("ETH")
    force(stage, await last_tx(stage), kind, confirmations)
    await copy.pay_out("ETH")


async def dies(stage: Stage, _network: BreakingNetwork, copy: Copy) -> None:
    await is_answered(stage, copy, TxKind.DEAD)


async def is_reverted(stage: Stage, _network: BreakingNetwork, copy: Copy) -> None:
    await is_answered(stage, copy, TxKind.REVERTED, 6)


async def is_refused(stage: Stage, network: BreakingNetwork, copy: Copy) -> None:
    network.before["broadcast"] = failing(RejectedError("refused"))
    await let_time_pass(stage, copy, PAYMENT_LIMITS.refusals + 1, step=1)


async def cannot_be_signed(stage: Stage, network: BreakingNetwork, copy: Copy) -> None:
    network.broken[REFUND_ETH] = RejectedError("no funds")
    await wait_out(stage, copy, 60, 600, 3600)


async def cannot_be_saved(stage: Stage, network: BreakingNetwork, copy: Copy) -> None:
    network.misread[REFUND_ETH] = {"chain_data": {"nonce": "\0"}}
    await wait_out(stage, copy, 60, 600, 3600)


async def gets_no_block_within_the_hour(stage: Stage, _network: BreakingNetwork, copy: Copy) -> None:
    await copy.pay_out("ETH")
    await let_time_pass(stage, copy, HOUR + MINUTE)


FAILURES: dict[str, Callable[[Stage, BreakingNetwork, Copy], Awaitable[None]]] = {
    "dies": dies,
    "is reverted": is_reverted,
    "is refused": is_refused,
    "cannot be signed": cannot_be_signed,
    "cannot be saved": cannot_be_saved,
    "gets no block within the hour": gets_no_block_within_the_hour,
}


async def further_refund_queued(stage: Stage, copy: Copy, moment: str) -> dict[str, str]:
    steps, status, _ = MOMENTS[moment]
    swap = await swap_at(stage, copy, steps)
    await advance_to(stage, copy, swap, SECOND_REFUND_QUEUED)
    assert (await stage.status(swap), await stage.column(FURTHER)) == (status, ["queued 0"])

    return swap


async def assert_the_main_payment_went_out_once(stage: Stage, swap: dict[str, str], moment: str) -> None:
    end = MOMENTS[moment][2]
    assert await stage.status(swap) == end
    main = stage.paid_out(swap) if end == "completed" else [amount for amount in stage.refunded(swap) if amount == "0.4999"]
    assert main == (["0.194"] if end == "completed" else ["0.4999"])
    assert await stage.column("SELECT payment_id FROM payment_txs GROUP BY payment_id HAVING count(*) > 1") == []


def assert_every_payment_was_checked(caplog: pytest.LogCaptureFixture) -> None:
    assert [record.getMessage() for record in caplog.records if "was not checked" in record.getMessage()] == []


async def fail_the_payout(stage: Stage, copy: Copy) -> None:
    await copy.pay_out("SOL")
    stage.networks["SOL"].forced_states[await last_tx(stage)] = TxState(TxKind.DEAD)
    await copy.pay_out("SOL")


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("moment", MOMENTS)
async def test_a_further_refund_that_is_given_up_leaves_the_swap_as_it_is(
    stage: Stage, moment: str, failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    _, status, end = MOMENTS[moment]

    async with breaking(stage) as (network, copy):
        swap = await further_refund_queued(stage, copy, moment)
        await FAILURES[failure](stage, network, copy)
        assert (await stage.status(swap), (await stage.log(swap))[-1]) == (status, GIVEN_UP)
        assert (await stage.read(swap))["reason"] == ("wrong_amount" if end == "refunded" else None)
        assert str((await stage.column(FURTHER))[0]).startswith("failed ")

        network.come_back()
        asked_to_send = (len(network.sent), network.calls.count("sign"))
        await stage.finish(copy)
        await let_time_pass(stage, copy, 2 * HOUR, step=10 * MINUTE)
        await stage.finish(copy)

    assert (len(network.sent), network.calls.count("sign")) == asked_to_send
    await assert_the_main_payment_went_out_once(stage, swap, moment)
    assert (await stage.log(swap)).count(GIVEN_UP) == 1
    assert await stage.column("SELECT count(*) FROM payments") == [2]
    assert_every_payment_was_checked(caplog)


@pytest.mark.parametrize("moment", ["paying out", "completed", "refunded"])
async def test_a_given_up_further_refund_that_goes_through_after_all_is_only_noted(
    stage: Stage, moment: str, caplog: pytest.LogCaptureFixture
) -> None:
    async with breaking(stage) as (network, copy):
        swap = await further_refund_queued(stage, copy, moment)
        await gets_no_block_within_the_hour(stage, network, copy)
        told = (await stage.status(swap), await stage.log(swap))
        stage.networks["ETH"].mine(6)
        await copy.pay_out("ETH")

        assert (await stage.status(swap), await stage.log(swap)) == told
        assert await stage.column(FURTHER_TX) == ["failed confirmed"]
        assert "went through after it was given up" in caplog.text
        await stage.finish(copy)

    await assert_the_main_payment_went_out_once(stage, swap, moment)
    assert await stage.column("SELECT count(*) FROM payment_txs") == [2]
    assert_every_payment_was_checked(caplog)


@pytest.mark.parametrize("error", [ProviderUnavailableError("no answer"), TimeoutError()], ids=repr)
@pytest.mark.parametrize("is_sent", [False, True], ids=["before the signing", "after the sending"])
async def test_a_silent_provider_gives_up_no_further_refund(stage: Stage, error: Exception, *, is_sent: bool) -> None:
    async with breaking(stage) as (network, copy):
        swap = await further_refund_queued(stage, copy, "completed")

        if is_sent:
            await copy.pay_out("ETH")

        network.go_down(error)
        await let_time_pass(stage, copy, 5 * HOUR, step=10 * MINUTE)
        network.come_back()
        assert await stage.column(FURTHER) == ["sent 0" if is_sent else "queued 0"]
        await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap)) == ("completed", ["0.2999"])
    assert (await stage.column(FURTHER), GIVEN_UP in await stage.log(swap)) == (["confirmed 0"], False)


@pytest.mark.parametrize("further", [TxKind.CONFIRMED, TxKind.DEAD])
async def test_a_further_refund_already_sent_when_the_payout_fails_is_followed_to_its_end(
    stage: Stage, further: TxKind, caplog: pytest.LogCaptureFixture
) -> None:
    async with stage.copy() as copy:
        swap = await further_refund_queued(stage, copy, "paying out")
        await copy.pay_out("ETH")
        further_tx = await last_tx(stage)
        await fail_the_payout(stage, copy)
        assert await stage.status(swap) == "failed"

        if further is TxKind.DEAD:
            force(stage, further_tx, further)
        else:
            stage.networks["ETH"].mine(6)

        await copy.pay_out("ETH")

    ending = GIVEN_UP if further is TxKind.DEAD else "refund_confirmed 6 6"
    assert (await stage.status(swap), (await stage.log(swap))[-1]) == ("failed", ending)
    assert await stage.column(FURTHER_TX) == [f"{'failed' if further is TxKind.DEAD else 'confirmed'} {further.value}"]
    assert_every_payment_was_checked(caplog)


async def test_a_further_refund_that_waits_for_a_retry_is_never_signed_once_its_swap_fails(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        swap = await further_refund_queued(stage, copy, "paying out")
        network.broken[REFUND_ETH] = RejectedError("no funds")
        await copy.pay_out("ETH")
        network.come_back()
        await fail_the_payout(stage, copy)
        signed = network.calls.count("sign")
        await let_time_pass(stage, copy, 2 * HOUR, step=10 * MINUTE)

    assert (await stage.status(swap), await stage.column(FURTHER)) == ("failed", ["retry_wait 1"])
    assert (network.calls.count("sign"), stage.refunded(swap)) == (signed, [])
