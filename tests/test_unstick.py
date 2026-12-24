import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import (
    COLLECTIONS,
    DAY,
    RARELY_ASKED,
    WHILE_LOST,
    bring_back,
    collected,
)
from deposit_steps import finished
from eth_account import Account
from eth_utils.address import to_checksum_address
from failing_payments import HOUR, MINUTE, OTHER_ETH, PAYOUT, TO_OTHER_ETH, get_stuck, let_time_pass
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED, SETTINGS, SOMEBODY, LocalEthereum
from scripted_provider import API_KEY, scripted_provider
from serving import health
from swapping import REFUND_ETH
from vanishing_deposits import PAYMENTS

from cambista.chains.base import RejectedError, Transfer, TxKind, WrongNetworkError
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.replacement import EthereumReplacement, Replacement
from cambista.chains.eth.wei import from_wei
from cambista.main import ethereum_replacement
from cambista.tools import unstick

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

    from controlled_network import ControlledNetwork
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
KEYS = {"ALCHEMY_API_KEY": API_KEY, "PAYOUT_SEED": PAYOUT_SEED, "DEPOSIT_SEED": DEPOSIT_SEED}
PAYOUT_WALLET = EthereumKeys("PAYOUT_SEED", PAYOUT_SEED).address(0)
TEST_WALLET = EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED).address(0)
GAS = 21_000
OLD_GAS_PRICE = 10**9
OLD_FEE = GAS * OLD_GAS_PRICE
FEE_INCREASE = GAS * (OLD_GAS_PRICE // 4 + 1)
SENT_VALUE = 10**16


def local(networks: Mapping[str, ControlledNetwork]) -> LocalEthereum:
    ethereum = networks["ETH"]
    assert isinstance(ethereum, LocalEthereum)

    return ethereum


@pytest.fixture
def network(networks: dict[str, ControlledNetwork]) -> LocalEthereum:
    return local(networks)


def replacing(network: LocalEthereum, deposit_index: int | None = None) -> EthereumReplacement:
    keys = EthereumKeys("PAYOUT_SEED", PAYOUT_SEED) if deposit_index is None else EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED)

    return EthereumReplacement(network.provider, keys, deposit_index or 0, network.payout_address(), SETTINGS)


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


def signed_earlier(deposit_index: int | None, to_address: str, value: int) -> str:
    seed = PAYOUT_SEED if deposit_index is None else DEPOSIT_SEED
    signed = Account.sign_transaction(
        {
            "type": 2,
            "chainId": SETTINGS.chain_id,
            "nonce": 0,
            "to": to_checksum_address(to_address),
            "value": value,
            "gas": GAS,
            "maxFeePerGas": OLD_GAS_PRICE,
            "maxPriorityFeePerGas": OLD_GAS_PRICE,
        },
        EthereumKeys("SEED", seed).account(deposit_index or 0).key,
    )

    return signed.raw_transaction.hex()


async def prepared_offline(deposit_index: int | None, to_address: str, value: int) -> Replacement:
    async with scripted_provider() as provider:
        provider.answers |= {"eth_getTransactionCount": "0x0", "eth_gasPrice": "0x1", "eth_getBalance": hex(value + OLD_FEE + FEE_INCREASE)}

        if deposit_index is not None and to_address == PAYOUT_WALLET:
            provider.answers["eth_getBalance"] = hex(value + OLD_FEE)

        async with ethereum_replacement(KEYS, deposit_index, replace(SETTINGS, provider_url=provider.url)) as ethereum:
            return await ethereum.prepare(signed_earlier(deposit_index, to_address, value))


@pytest.mark.parametrize("value", [SENT_VALUE, FEE_INCREASE + 1])
async def test_a_collection_pays_the_higher_fee_out_of_what_it_sends(value: int) -> None:
    ready = await prepared_offline(3, PAYOUT_WALLET, value)

    assert ready.tx.amount == from_wei(value - FEE_INCREASE)
    assert ready.tx.amount + ready.new_fee == from_wei(value) + ready.old_fee


@pytest.mark.parametrize("value", [FEE_INCREASE, 1])
async def test_a_collection_the_higher_fee_would_take_whole_is_not_replaced(value: int) -> None:
    with pytest.raises(RejectedError, match=r"the fee goes up by 0\.000005250000021 ETH, which takes all of"):
        await prepared_offline(3, PAYOUT_WALLET, value)


@pytest.mark.parametrize(
    ("deposit_index", "to_address"),
    [(None, SOMEBODY), (None, PAYOUT_WALLET), (3, SOMEBODY), (0, TEST_WALLET)],
    ids=["payout", "payout to the payout wallet", "refund", "example deposit"],
)
async def test_any_other_payment_keeps_its_exact_value(deposit_index: int | None, to_address: str) -> None:
    ready = await prepared_offline(deposit_index, to_address, SENT_VALUE)

    assert ready.tx.amount == from_wei(SENT_VALUE)


async def stuck_collection_beside_a_lost_deposit(stage: Stage, copy: Copy) -> tuple[dict[str, str], str]:
    network = local(stage.networks)
    swap = await finished(stage, copy)
    lost = stage.deposit(swap, "0.3")
    network.mine()
    await copy.find_deposits()
    network.forget(lost)

    for _ in range(WHILE_LOST // HOUR):
        network.mine()
        stage.clock.advance(HOUR)
        await copy.find_deposits()

        if await stage.column(COLLECTIONS):
            break

    await copy.pay_out("ETH")

    return swap, lost


@pytest.mark.local_only
@pytest.mark.parametrize("is_given_up", [False, True], ids=["still followed", "given up"])
async def test_a_deposit_that_came_back_is_refunded_after_its_stuck_collection_is_replaced(stage: Stage, *, is_given_up: bool) -> None:
    network = local(stage.networks)

    async with stage.copy(RARELY_ASKED) as copy:
        swap, lost = await stuck_collection_beside_a_lost_deposit(stage, copy)
        [index] = await stage.column("SELECT deposit_index FROM swaps")
        [*_, stuck] = await stage.tx_hashes()
        [value] = await stage.column("SELECT amount FROM payment_txs ORDER BY id DESC LIMIT 1")
        [raw_tx] = await stage.column("SELECT raw_tx FROM payment_txs ORDER BY id DESC LIMIT 1")
        assert isinstance(index, int)
        assert isinstance(value, Decimal)
        assert isinstance(raw_tx, bytes)

        if is_given_up:
            await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
            assert await stage.column(COLLECTIONS) == ["failed"]

        network.anvil.ask("anvil_dropTransaction", stuck)
        bring_back(stage, lost)
        await copy.find_deposits()
        network.fee = network.fee * 4
        sent = await unstuck(network, raw_tx.hex(), index)
        network.mine(6)
        stage.clock.advance(11 * MINUTE)
        await stage.finish(copy, passes=6)
        stage.clock.advance(DAY)
        await stage.finish(copy)

    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep failed", "refund confirmed"]
    assert collected(stage) == [sent.tx.amount]
    assert sent.tx.amount + sent.new_fee == value + sent.old_fee
    assert (len(stage.refunded(swap)), network.held(swap["deposit_address"])) == (1, 0)
