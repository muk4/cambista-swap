import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from failing_payments import OTHER_ETH, PAYOUT, TO_OTHER_ETH, get_stuck
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED, SETTINGS, SOMEBODY, LocalEthereum
from scripted_provider import API_KEY, scripted_provider
from serving import health
from swapping import REFUND_ETH

from cambista.chains.base import RejectedError, Transfer, TxKind, WrongNetworkError
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.replacement import EthereumReplacement, Replacement
from cambista.main import ethereum_replacement
from cambista.tools import unstick

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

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


def replacing(network: LocalEthereum, deposit_index: int | None = None) -> EthereumReplacement:
    keys = EthereumKeys("PAYOUT_SEED", PAYOUT_SEED) if deposit_index is None else EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED)

    return EthereumReplacement(network.provider, keys, deposit_index or 0, SETTINGS)


async def unstuck(network: LocalEthereum, transaction: str, deposit_index: int | None = None) -> Replacement:
    ethereum = replacing(network, deposit_index)
    ready = await ethereum.prepare(transaction)
    await ethereum.send(ready)

    return ready


@pytest.mark.local_only
async def test_the_owner_replaces_a_stuck_payout_and_the_queue_moves_on(stage: Stage) -> None:
    network = local(stage.networks)

    async with stage.copy() as copy:
        stuck = await get_stuck(stage, copy, PAYOUT)
        waiting = await stage.queue_payout(copy, **TO_OTHER_ETH)
        await copy.pay_out("ETH")
        assert await health(stage.client) == (200, "DEGRADED: QUEUE_STUCK ETH, SWAP_FAILED")
        saved = await stage.column("SELECT payment_txs::text FROM payment_txs")

        sent = await unstuck(network, stuck)
        assert await stage.column("SELECT payment_txs::text FROM payment_txs") == saved

        network.mine(6)
        await copy.pay_out("ETH")
        assert await health(stage.client) == (200, "DEGRADED: SWAP_FAILED")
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
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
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
    tx = await network.send(Transfer(3, SOMEBODY, AMOUNT))

    with pytest.raises(RejectedError, match=f"{address} needs 0.00002"):
        await unstuck(network, tx.tx_hash, 3)

    network.anvil.ask("anvil_setBalance", address, hex(2 * 10**16))
    sent = await unstuck(network, tx.tx_hash, 3)
    network.mine()

    assert network.received(SOMEBODY) == {sent.tx.tx_hash: tx.amount}


@pytest.mark.local_only
async def test_nothing_is_sent_for_a_transaction_in_a_block_or_from_another_address(network: LocalEthereum) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))

    with pytest.raises(RejectedError, match="this seed gives"):
        await unstuck(network, tx.tx_hash, 0)

    network.mine()

    with pytest.raises(RejectedError, match="already in a block"):
        await unstuck(network, tx.tx_hash)

    assert list(network.received(SOMEBODY)) == [tx.tx_hash]


async def run(monkeypatch: pytest.MonkeyPatch, network: LocalEthereum, *arguments: str) -> None:
    @asynccontextmanager
    async def on_anvil(_environment: Mapping[str, str], deposit_index: int | None) -> AsyncGenerator[EthereumReplacement]:
        yield replacing(network, deposit_index)

    monkeypatch.setattr(sys, "argv", ["unstick", *arguments])
    monkeypatch.setattr(unstick, "ethereum_replacement", on_anvil)
    await unstick.main()


@pytest.mark.local_only
async def test_the_script_shows_the_new_hash_before_it_sends(
    network: LocalEthereum, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    shown_before_sending: list[str] = []
    ask = network.provider.ask

    async def watch(method: str, *question: object) -> object:
        if method == "eth_sendRawTransaction":
            shown_before_sending.append(capsys.readouterr().out)

        return await ask(method, *question)

    monkeypatch.setattr(network.provider, "ask", watch)
    await run(monkeypatch, network, tx.tx_hash)
    network.mine()
    [sent] = network.received(SOMEBODY)

    assert sent != tx.tx_hash
    assert shown_before_sending[0].startswith(
        f"Sending {sent}\nIt pays 0.01 ETH from {network.payout_address()} to {SOMEBODY.lower()} with nonce 0.\n"
    )
    assert f"check {sent} and {tx.tx_hash} in the explorer" in shown_before_sending[0]
    assert capsys.readouterr().out == "The network has it.\n"


@pytest.mark.local_only
async def test_a_lost_answer_is_not_told_as_nothing_sent_and_a_second_run_says_that_the_network_has_it(
    network: LocalEthereum, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tx = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    network.provider.lost_answers.add("eth_sendRawTransaction")

    with pytest.raises(SystemExit) as ended:
        await run(monkeypatch, network, tx.raw_tx.hex())

    new_hash = capsys.readouterr().out.splitlines()[0].removeprefix("Sending ")
    assert str(ended.value).startswith("It may have been sent, although the answer was: ")
    assert f"check {new_hash} and {tx.tx_hash} in the explorer" in str(ended.value)

    network.provider.lost_answers.clear()
    await run(monkeypatch, network, tx.raw_tx.hex())
    said = capsys.readouterr().out
    assert said.startswith(f"Sending {new_hash}\n")
    assert said.endswith("The network has it.\n")

    network.mine()
    assert list(network.received(SOMEBODY)) == [new_hash]


@pytest.mark.local_only
async def test_a_refusal_after_the_attempt_also_tells_what_to_check(network: LocalEthereum, monkeypatch: pytest.MonkeyPatch) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    ethereum = replacing(network)
    ready = await ethereum.prepare(tx.tx_hash)
    network.mine()

    with pytest.raises(RejectedError, match="nonce too low"):
        await ethereum.send(ready)

    with pytest.raises(SystemExit, match="This run sent nothing: a transaction with nonce 0 is already in a block"):
        await run(monkeypatch, network, tx.tx_hash)


@pytest.mark.local_only
@pytest.mark.parametrize(
    "lie", [{"to": OTHER_ETH.lower()}, {"value": "0xde0b6b3a7640000"}, {"nonce": "0x5"}, {"input": "0x01"}, {"r": None}], ids=str
)
async def test_a_provider_that_says_something_else_about_the_hash_gets_nothing_signed(
    network: LocalEthereum, monkeypatch: pytest.MonkeyPatch, lie: dict[str, object]
) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    ask = network.provider.ask

    async def lying(method: str, *question: object) -> object:
        answer = await ask(method, *question)

        return {**answer, **lie} if method == "eth_getTransactionByHash" else answer

    monkeypatch.setattr(network.provider, "ask", lying)

    with pytest.raises(RejectedError, match="does not have this hash"):
        await replacing(network).prepare(tx.tx_hash)


async def test_nothing_but_the_chain_is_asked_about_on_another_one() -> None:
    async with scripted_provider() as provider:
        provider.answers["eth_chainId"] = "0x1"

        with pytest.raises(WrongNetworkError):
            async with ethereum_replacement(KEYS, None, replace(SETTINGS, provider_url=provider.url)) as ethereum:
                await ethereum.prepare("0x12")

        assert list(provider.asked) == ["eth_chainId"]


@pytest.mark.parametrize("given", ["0x12", "nonsense", "12" * 60])
async def test_something_else_than_a_transaction_is_refused(given: str) -> None:
    async with scripted_provider() as provider, ethereum_replacement(KEYS, None, replace(SETTINGS, provider_url=provider.url)) as ethereum:
        with pytest.raises(RejectedError, match="neither the hash nor the raw content"):
            await ethereum.prepare(given)


async def test_a_missing_key_is_named_and_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["unstick", "0x12"])

    for name in KEYS:
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(SystemExit, match="This run sent nothing: PAYOUT_SEED is not set"):
        await unstick.main()

    monkeypatch.setenv("PAYOUT_SEED", PAYOUT_SEED)

    with pytest.raises(SystemExit, match="This run sent nothing: ALCHEMY_API_KEY is not set"):
        await unstick.main()
