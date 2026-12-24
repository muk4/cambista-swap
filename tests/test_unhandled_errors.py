from dataclasses import replace
from typing import TYPE_CHECKING

import asyncpg
import pytest
from alerting import OK, SERVER, degraded, watched
from database_session import session
from failing_payments import PAYOUT, breaking, failing, force, get_stuck, send
from interfering_network import InterferingNetwork, provider_down
from serving import health
from swapping import REFUND_ETH, create

from cambista.chains.base import ProviderUnavailableError, Reading, TxKind

if TYPE_CHECKING:
    from stage import Stage

    from cambista.chains.base import ChainAdapter, Cursor, WatchedAddresses

pytestmark = pytest.mark.anyio

SILENCES = [ProviderUnavailableError("try later"), TimeoutError(), ConnectionError()]
SILENCE_NAMES = ["provider", "time", "line"]


class BrokenReads(InterferingNetwork):
    def __init__(self, network: ChainAdapter, *failures: Exception) -> None:
        super().__init__(network)
        self._failures = failures

    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        return replace(await super().find_deposits(addresses, cursor), failures=self._failures)


async def test_a_read_that_broke_on_one_address_is_told(stage: Stage) -> None:
    network = BrokenReads(stage.networks["ETH"], RuntimeError("a bug"))

    async with stage.copy(ETH=network) as copy:
        await copy.find_deposits()

    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


@pytest.mark.parametrize("silence", SILENCES, ids=SILENCE_NAMES)
async def test_a_provider_that_did_not_answer_about_one_address_is_no_error(stage: Stage, silence: Exception) -> None:
    async with stage.copy(ETH=BrokenReads(stage.networks["ETH"], silence)) as copy:
        await copy.find_deposits()

    assert await health(stage.client) == OK


async def test_a_deposit_check_that_breaks_is_told(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    network.before["deposit_state"] = failing(RuntimeError("a bug"))
    stage.deposit(await stage.create())

    async with stage.copy(ETH=network) as copy:
        await copy.find_deposits()

    assert "deposit_state" in network.calls
    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


@pytest.mark.parametrize("silence", SILENCES, ids=SILENCE_NAMES)
async def test_a_provider_that_does_not_answer_about_a_deposit_is_no_error(stage: Stage, silence: Exception) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    network.before["deposit_state"] = failing(silence)
    stage.deposit(await stage.create())

    async with stage.copy(ETH=network) as copy:
        await copy.find_deposits()

    assert "deposit_state" in network.calls
    assert await health(stage.client) == OK


async def test_a_deposit_answer_that_cannot_be_saved_is_told(stage: Stage) -> None:
    stage.deposit(await stage.create())

    async with stage.copy() as copy:
        await copy.find_deposits()
        assert await health(stage.client) == OK

        async with stage.crash_on_writing("deposits"):
            await copy.find_deposits()

    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


async def test_a_question_about_a_sent_payment_that_breaks_is_told(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        await send(stage, copy, PAYOUT)
        network.before["tx_state"] = failing(RuntimeError("a bug"))
        await copy.pay_out("ETH")

    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


async def test_a_signing_that_breaks_is_told(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        await PAYOUT.queue(stage, copy)
        network.broken[REFUND_ETH] = RuntimeError("a bug")
        await copy.pay_out("ETH")

    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


async def test_a_transaction_that_cannot_be_saved_is_told(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        await PAYOUT.queue(stage, copy)
        network.misread[REFUND_ETH] = {"tx_hash": "\x00"}
        await copy.pay_out("ETH")

    assert await stage.column("SELECT status FROM payments") == ["retry_wait"]
    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


@pytest.mark.parametrize(
    ("signing", "check"),
    [(RuntimeError("a bug"), ConnectionError()), (ProviderUnavailableError("try later"), RuntimeError("a bug"))],
    ids=["signing", "check"],
)
async def test_a_bug_met_while_the_network_is_silent_is_told(stage: Stage, signing: Exception, check: Exception) -> None:
    async with breaking(stage) as (network, copy):
        await PAYOUT.queue(stage, copy)
        network.before |= {"sign": failing(signing), "check_testnet": failing(check)}
        await copy.pay_out("ETH")

    assert await health(stage.client) == degraded("UNHANDLED_ERROR ETH")


async def test_a_signature_that_was_given_ends_the_count_of_the_silence(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        await PAYOUT.queue(stage, copy)
        network.before |= {"sign": failing(ProviderUnavailableError("try later")), "check_testnet": provider_down}
        await copy.pay_out("ETH")
        stage.clock.advance(599)
        network.come_back()
        await copy.pay_out("ETH")
        stage.clock.advance(2)
        network.before["tx_state"] = provider_down
        await copy.pay_out("ETH")

        assert await health(stage.client) == OK

        stage.clock.advance(601)
        await copy.pay_out("ETH")

    assert await health(stage.client) == degraded("PROVIDER_DOWN ETH")


async def test_a_given_up_payment_that_gets_no_answer_is_told(stage: Stage) -> None:
    async with breaking(stage) as (network, copy):
        tx_hash = await get_stuck(stage, copy, PAYOUT)
        force(stage, tx_hash, TxKind.PENDING, 1)
        await copy.pay_out("ETH")
        network.before["tx_state"] = provider_down
        await copy.pay_out("ETH")

        assert await health(stage.client) == degraded("SWAP_FAILED")

        stage.clock.advance(601)
        await copy.pay_out("ETH")

    assert await health(stage.client) == degraded("PROVIDER_DOWN ETH", "SWAP_FAILED")


async def test_a_database_that_asks_to_try_again_is_no_unhandled_error_of_a_request(database_url: str) -> None:
    async with watched(database_url, replace(SERVER, database_lock_timeout_seconds=0.2)) as service:
        async with session(database_url) as other, other.transaction():
            await other.execute("LOCK TABLE chain_state IN EXCLUSIVE MODE")

            with pytest.raises(asyncpg.LockNotAvailableError):
                await create(service.client)

        assert await service.health() == OK
