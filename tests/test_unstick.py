import sys
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from failing_payments import OTHER_ETH, PAYOUT, TO_OTHER_ETH, get_stuck
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED, SETTINGS, SOMEBODY, LocalEthereum
from scripted_provider import API_KEY, scripted_provider
from serving import health
from swapping import REFUND_ETH

from cambista.chains.base import RejectedError, SignedTx, Transfer, TxKind, WrongNetworkError
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.replacement import EthereumReplacement, Replacement
from cambista.main import replace_stuck_ethereum
from cambista.tools import unstick

if TYPE_CHECKING:
    from collections.abc import Mapping

    from controlled_network import ControlledNetwork
    from stage import Stage

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
KEYS = {"ALCHEMY_API_KEY": API_KEY, "PAYOUT_SEED": PAYOUT_SEED, "DEPOSIT_SEED": DEPOSIT_SEED}


def local(networks: Mapping[str, ControlledNetwork]) -> LocalEthereum:
    ethereum = networks["ETH"]
    assert isinstance(ethereum, LocalEthereum)

    return ethereum


@pytest.fixture
def network(networks: dict[str, ControlledNetwork]) -> LocalEthereum:
    return local(networks)


async def unstuck(network: LocalEthereum, transaction: str, deposit_index: int | None = None) -> Replacement:
    keys = EthereumKeys("PAYOUT_SEED", PAYOUT_SEED) if deposit_index is None else EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED)

    return await EthereumReplacement(network.provider, keys, SETTINGS).send(transaction, deposit_index or 0)


async def send(network: LocalEthereum, transfer: Transfer) -> SignedTx:
    tx = await network.sign(transfer)
    await network.broadcast(tx)

    return tx


@pytest.mark.local_only
async def test_the_owner_replaces_a_stuck_payout_and_the_queue_moves_on(stage: Stage) -> None:
    network = local(stage.networks)

    async with stage.copy() as copy:
        stuck = await get_stuck(stage, copy, PAYOUT)
        waiting = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await copy.pay_out("ETH")
        assert await health(stage.client) == (200, "DEGRADED: QUEUE_STUCK ETH")
        saved = await stage.column("SELECT payment_txs::text FROM payment_txs")

        sent = await unstuck(network, stuck)
        assert await stage.column("SELECT payment_txs::text FROM payment_txs") == saved

        network.mine(6)
        await copy.pay_out("ETH")
        assert await health(stage.client) == (200, "OK")
        await stage.finish(copy)

    assert list(network.received(REFUND_ETH)) == [sent.tx.tx_hash]
    assert network.received(REFUND_ETH)[sent.tx.tx_hash] == sent.tx.amount
    assert await stage.status(waiting) == "completed"
    assert len(network.received(OTHER_ETH)) == 1
    assert await stage.column("SELECT state FROM payment_txs ORDER BY id") == [TxKind.DEAD, TxKind.CONFIRMED]


@pytest.mark.local_only
@pytest.mark.parametrize("prefix", ["0x", "\\x", ""])
async def test_the_raw_transaction_is_enough_when_the_network_forgot_it(network: LocalEthereum, prefix: str) -> None:
    tx = await network.sign(Transfer(None, SOMEBODY, AMOUNT))

    with pytest.raises(RejectedError, match="raw_tx"):
        await unstuck(network, tx.tx_hash)

    sent = await unstuck(network, f"{prefix}{tx.raw_tx.hex()}")
    network.mine(6)

    assert (sent.nonce, sent.to_address, sent.tx.amount) == (0, SOMEBODY.lower(), AMOUNT)
    assert (await network.tx_state(sent.tx)).kind is TxKind.CONFIRMED
    assert (await network.tx_state(tx)).kind is TxKind.DEAD


@pytest.mark.local_only
@pytest.mark.parametrize(("market", "raised"), [(1, Decimal("1.25")), (3, Decimal(3))])
async def test_the_new_fee_beats_both_the_old_one_and_the_market(network: LocalEthereum, market: int, raised: Decimal) -> None:
    tx = await send(network, Transfer(None, SOMEBODY, AMOUNT))
    network.fee = network.fee * market
    sent = await unstuck(network, tx.tx_hash)

    assert sent.new_fee / sent.old_fee == pytest.approx(raised, rel=Decimal("0.001"))

    again = await unstuck(network, sent.tx.tx_hash)
    network.mine()

    assert list(network.received(SOMEBODY)) == [again.tx.tx_hash]


@pytest.mark.local_only
async def test_a_stuck_refund_says_how_much_its_address_needs(network: LocalEthereum) -> None:
    address = network.deposit_address(3)
    network.pay(address, AMOUNT)
    network.mine()
    tx = await send(network, Transfer(3, SOMEBODY, AMOUNT))

    with pytest.raises(RejectedError, match=f"{address} needs 0.00002"):
        await unstuck(network, tx.tx_hash, 3)

    network.anvil.ask("anvil_setBalance", address, hex(2 * 10**16))
    sent = await unstuck(network, tx.tx_hash, 3)
    network.mine()

    assert network.received(SOMEBODY) == {sent.tx.tx_hash: tx.amount}


@pytest.mark.local_only
async def test_nothing_is_sent_for_a_transaction_in_a_block_or_from_another_address(network: LocalEthereum) -> None:
    tx = await send(network, Transfer(None, SOMEBODY, AMOUNT))

    with pytest.raises(RejectedError, match="this seed gives"):
        await unstuck(network, tx.tx_hash, 0)

    network.mine()

    with pytest.raises(RejectedError, match="already used in a block"):
        await unstuck(network, tx.tx_hash)

    assert list(network.received(SOMEBODY)) == [tx.tx_hash]


async def test_nothing_is_asked_about_on_another_chain() -> None:
    async with scripted_provider() as provider:
        provider.answers["eth_chainId"] = "0x1"

        with pytest.raises(WrongNetworkError):
            await replace_stuck_ethereum(KEYS, "0x12", None, replace(SETTINGS, provider_url=provider.url))

        assert list(provider.asked) == ["eth_chainId"]


@pytest.mark.parametrize("missing", ["ALCHEMY_API_KEY", "PAYOUT_SEED"])
async def test_a_missing_key_is_named(missing: str) -> None:
    with pytest.raises(ValueError, match=f"{missing} is not set"):
        await replace_stuck_ethereum({**KEYS, missing: ""}, "0x12", None)


async def run(monkeypatch: pytest.MonkeyPatch, *arguments: str, error: Exception | None = None) -> list[object]:
    asked: list[object] = []
    tx = SignedTx("0xnew", b"", {}, Decimal("0.0100"))

    async def replaced(_environment: Mapping[str, str], transaction: str, deposit_index: int | None) -> Replacement:
        asked.extend([transaction, deposit_index])

        if error is not None:
            raise error

        return Replacement(tx, "0xsender", "0xreceiver", 7, Decimal("0.000021"), Decimal("0.00005"))

    monkeypatch.setattr(sys, "argv", ["unstick", *arguments])
    monkeypatch.setattr(unstick, "replace_stuck_ethereum", replaced)
    await unstick.main()

    return asked


async def test_the_script_tells_what_it_sent(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert await run(monkeypatch, "0xold") == ["0xold", None]
    assert await run(monkeypatch, "0xold", "--deposit-index", "4") == ["0xold", 4]
    assert capsys.readouterr().out.startswith(
        "Sent 0xnew\nIt pays 0.01 ETH from 0xsender to 0xreceiver with nonce 7.\nThe most it can cost in fees went up from 0.000021 to 0.00005 ETH.\n"
    )


async def test_the_script_says_why_nothing_was_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit, match="Nothing was sent: too late"):
        await run(monkeypatch, "0xold", error=RejectedError("too late"))
