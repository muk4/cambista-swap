import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from local_bitcoin import bitcoin_of
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from mempool_stand_in import mempool_stand_in

from cambista.chains.base import RejectedError, SignedTx, Transfer, TxKind, TxState, WrongNetworkError
from cambista.chains.btc.replacement import BitcoinReplacement, Replacement
from cambista.config import BITCOIN
from cambista.main import bitcoin_replacement
from cambista.tools import unstick

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

    from controlled_network import ControlledNetwork
    from local_bitcoin import LocalBitcoin

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.001")
SOMEBODY = "mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn"
KEYS = {"PAYOUT_SEED": PAYOUT_SEED, "DEPOSIT_SEED": DEPOSIT_SEED}


@pytest.fixture
def network(networks: dict[str, ControlledNetwork]) -> LocalBitcoin:
    return bitcoin_of(networks)


def replacing(network: LocalBitcoin, deposit_index: int | None = None, *, may_pass_ceiling: bool = False) -> BitcoinReplacement:
    keys = network.payout_keys if deposit_index is None else network.deposit_keys

    return BitcoinReplacement(network.provider, keys, deposit_index, network.settings, may_pass_ceiling=may_pass_ceiling)


async def unstuck(network: LocalBitcoin, transaction: str, deposit_index: int | None = None) -> Replacement:
    bitcoin = replacing(network, deposit_index)
    ready = await bitcoin.prepare(transaction)
    await bitcoin.send(ready)

    return ready


async def sent(network: LocalBitcoin, order: Transfer) -> SignedTx:
    tx = await network.sign(order)
    await network.broadcast(tx)

    return tx


@pytest.mark.local_only
@pytest.mark.parametrize(("market", "least_raise"), [(1, Decimal("1.24")), (3, Decimal("2.9"))])
async def test_a_payout_is_replaced_by_the_same_one_with_a_higher_fee(network: LocalBitcoin, market: int, least_raise: Decimal) -> None:
    tx = await sent(network, Transfer(None, SOMEBODY, AMOUNT))
    network.stand_in.fastest_fee *= market
    first = await unstuck(network, tx.tx_hash)
    again = await unstuck(network, first.tx.tx_hash)
    network.mine()

    assert first.new_fee / first.old_fee >= least_raise
    assert again.new_fee > again.old_fee == first.new_fee
    assert again.tx.chain_data["spends"] == tx.chain_data["spends"]
    assert network.received(SOMEBODY) == {again.tx.tx_hash: AMOUNT}
    assert [(await network.tx_state(old)).kind for old in (tx, first.tx)] == [TxKind.DEAD] * 2


@pytest.mark.local_only
async def test_the_raw_transaction_is_enough_when_the_network_forgot_it(network: LocalBitcoin) -> None:
    tx = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    by_hash = replacing(network).prepare(tx.tx_hash)

    with pytest.raises(RejectedError, match="raw_tx"):
        await by_hash

    ready = await unstuck(network, f"\\x{tx.raw_tx.hex()}")
    network.mine()

    assert network.received(SOMEBODY) == {ready.tx.tx_hash: AMOUNT}


@pytest.mark.local_only
@pytest.mark.parametrize("is_collection", [False, True], ids=["refund", "collection"])
async def test_a_transfer_from_a_deposit_address_pays_the_higher_fee_out_of_what_it_sends(network: LocalBitcoin, *, is_collection: bool) -> None:
    address = network.deposit_address(3)
    deposit, other = network.pay(address, AMOUNT), network.pay(address, AMOUNT)
    network.mine()
    receiver = network.payout_address() if is_collection else SOMEBODY
    tx = await sent(network, Transfer(3, receiver, AMOUNT, deposit=deposit))
    ready = await unstuck(network, tx.tx_hash, 3)
    network.mine()

    assert ready.tx.amount + ready.new_fee == tx.amount + ready.old_fee == AMOUNT
    assert network.received(receiver)[ready.tx.tx_hash] == ready.tx.amount
    assert network.unspent(address) == {other}


@pytest.mark.local_only
async def test_a_transfer_the_higher_fee_would_take_whole_is_not_replaced(network: LocalBitcoin) -> None:
    amount = Decimal("0.00002")
    deposit = network.pay(network.deposit_address(3), amount)
    network.mine()
    tx = await sent(network, Transfer(3, SOMEBODY, amount, deposit=deposit))
    network.stand_in.fastest_fee = 100

    with pytest.raises(RejectedError, match="too small for the higher fee"):
        await unstuck(network, tx.tx_hash, 3)


@pytest.mark.local_only
@pytest.mark.parametrize(("deposit_index", "payer"), [(None, "the wallet"), (3, "the receiver")])
async def test_the_fee_goes_over_the_ceiling_only_when_the_owner_says_so(network: LocalBitcoin, deposit_index: int | None, payer: str) -> None:
    network.stand_in.fastest_fee = 1000
    deposit = network.pay(network.deposit_address(3), AMOUNT)
    network.mine()
    tx = await sent(network, Transfer(deposit_index, SOMEBODY, AMOUNT, deposit=deposit if deposit_index else None))

    with pytest.raises(RejectedError, match=rf"new fee would be 0\.000\d+ BTC, 62\.\d satoshi .* ceiling of 50, and {payer}.*--above-fee-ceiling"):
        await unstuck(network, tx.tx_hash, deposit_index)

    assert await network.tx_state(tx) == TxState(TxKind.PENDING)
    bitcoin = replacing(network, deposit_index, may_pass_ceiling=True)
    ready = await bitcoin.prepare(tx.tx_hash)
    await bitcoin.send(ready)
    network.mine()

    assert ready.new_fee > ready.old_fee
    assert list(network.received(SOMEBODY)) == [ready.tx.tx_hash]


@pytest.mark.local_only
async def test_nothing_is_sent_for_a_transaction_in_a_block_or_from_another_address(network: LocalBitcoin) -> None:
    tx = await sent(network, Transfer(None, SOMEBODY, AMOUNT))

    with pytest.raises(RejectedError, match="does not belong to"):
        await unstuck(network, tx.tx_hash, 1)

    ready = await replacing(network).prepare(tx.tx_hash)
    network.mine()

    with pytest.raises(RejectedError):
        await replacing(network).send(ready)

    with pytest.raises(RejectedError, match="already in a block"):
        await unstuck(network, tx.tx_hash)

    assert network.received(SOMEBODY) == {tx.tx_hash: AMOUNT}


@pytest.mark.local_only
async def test_the_script_shows_what_it_sends(network: LocalBitcoin, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    @asynccontextmanager
    async def on_regtest(_environment: Mapping[str, str], deposit_index: int | None, *, may_pass_ceiling: bool) -> AsyncGenerator[BitcoinReplacement]:
        yield replacing(network, deposit_index, may_pass_ceiling=may_pass_ceiling)

    network.stand_in.fastest_fee = 1000
    tx = await sent(network, Transfer(None, SOMEBODY, AMOUNT))
    monkeypatch.setattr(sys, "argv", ["unstick", tx.tx_hash, "--asset", "BTC"])
    monkeypatch.setattr(unstick, "bitcoin_replacement", on_regtest)

    with pytest.raises(SystemExit, match="This run sent nothing: the new fee would be"):
        await unstick.main()

    monkeypatch.setattr(sys, "argv", [*sys.argv, "--above-fee-ceiling"])
    await unstick.main()
    network.mine()

    [new_hash] = network.received(SOMEBODY)
    said = capsys.readouterr().out
    spends = tx.chain_data["spends"]
    assert said.startswith(f"Sending {new_hash}\nIt pays 0.001 BTC from {network.payout_address()} to {SOMEBODY} spending {spends}.\n")
    assert f"check {new_hash} and {tx.tx_hash} in the explorer. Only one transaction spending {spends} can go through." in said
    assert said.endswith("The network has it.\n")


async def test_nothing_is_asked_on_another_network() -> None:
    async with mempool_stand_in("0" * 64) as provider:
        with pytest.raises(WrongNetworkError):
            async with bitcoin_replacement(KEYS, None, replace(BITCOIN, provider_url=provider.url)) as bitcoin:
                await bitcoin.prepare("12" * 32)

        assert [*provider.asked] == ["block-height"]


@pytest.mark.parametrize("given", ["0x12", "nonsense", "12" * 60])
async def test_something_else_than_a_transaction_is_refused(given: str) -> None:
    async with (
        mempool_stand_in(BITCOIN.genesis_hash) as provider,
        bitcoin_replacement(KEYS, None, replace(BITCOIN, provider_url=provider.url)) as bitcoin,
    ):
        with pytest.raises(RejectedError, match="neither the hash nor the raw content"):
            await bitcoin.prepare(given)


async def test_a_missing_seed_is_named_and_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["unstick", "12", "--asset", "BTC", "--deposit-index", "3"])
    monkeypatch.delenv("DEPOSIT_SEED", raising=False)

    with pytest.raises(SystemExit, match="This run sent nothing: DEPOSIT_SEED is not set"):
        await unstick.main()


async def test_the_ceiling_is_only_a_matter_of_bitcoin(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["unstick", "12", "--above-fee-ceiling"])

    with pytest.raises(SystemExit):
        await unstick.main()

    assert "only for BTC" in capsys.readouterr().err
