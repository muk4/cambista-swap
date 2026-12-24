import asyncio
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import COLLECTIONS, DAY, collected, collection_sent
from eth_account import Account
from eth_account.typed_transactions.typed_transaction import TypedTransaction
from hexbytes import HexBytes
from interfering_network import InterferingNetwork
from local_ethereum import DEPOSIT_SEED, PLAIN_TRANSFER_GAS, SETTINGS, SOMEBODY, UNITS_IN_10_SECONDS, LocalEthereum
from swapping import SOL_TO_ETH

from cambista.chains.base import (
    AmountBelowFeeError,
    Deposit,
    ProviderUnavailableError,
    Reading,
    RejectedError,
    Transfer,
    TxKind,
    TxState,
    WrongNetworkError,
)
from cambista.chains.eth import refusals
from cambista.chains.eth.blocks import EthereumBlocks
from cambista.chains.eth.deposit_reader import DepositReader
from cambista.chains.eth.provider import ProviderRefusalError
from cambista.chains.eth.wei import from_wei, to_wei
from cambista.config import PAYMENT_LIMITS, Config

if TYPE_CHECKING:
    from controlled_network import ControlledNetwork
    from stage import Stage

    from cambista.chains.base import Cursor, SignedTx

pytestmark = [pytest.mark.anyio, pytest.mark.local_only]

AMOUNT = Decimal("0.01")
NEW_ADDRESS = "0x52908400098527886E0F7030069857D2E4169EE7"
CONTRACT = "0x8617E340B3D01FA5F11F306F4090FD50E238070D"
FORWARDING_CODE = "0x5f5f5f5f3473{address}5af1"
TRANSFER_EVENT = "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TOKEN_CODE = f"0x600a5f5260043573{SOMEBODY[2:]}7f{TRANSFER_EVENT}60205fa300"
NEW_ACCOUNT_GAS = 204_600
STACK_EXHAUSTING_CODE = "0x5b5f5f56"
GAS_BURNING_CODE = "0x5b5f56"


@pytest.fixture
def network(networks: dict[str, ControlledNetwork]) -> LocalEthereum:
    ethereum = networks["ETH"]
    assert isinstance(ethereum, LocalEthereum)

    return ethereum


def content(tx: SignedTx) -> dict[str, int]:
    return TypedTransaction.from_bytes(HexBytes(tx.raw_tx)).as_dict()


async def read_ten_blocks(network: LocalEthereum) -> tuple[str, Cursor]:
    address = network.deposit_address(1)
    network.mine(10)

    return address, (await network.find_deposits([address], None)).cursor


def reader(network: LocalEthereum) -> DepositReader:
    return DepositReader(network.provider, EthereumBlocks(network.provider, SETTINGS.confirmations), SETTINGS)


async def read_all(reader: DepositReader, addresses: list[str], cursor: Cursor | None) -> tuple[list[Deposit], Cursor, int]:
    found: list[Deposit] = []

    for reads in range(1, 1000):
        reading = await reader.read(addresses, cursor)
        found += reading.deposits
        cursor = reading.cursor

        if reading.is_complete:
            return found, cursor, reads

    pytest.fail("The reads never reached the newest block")


async def test_a_payout_costs_two_and_a_half_times_the_market_fee_on_top_of_its_amount(network: LocalEthereum) -> None:
    before, fee = network.funds, network.fee
    market_price = int(network.anvil.ask("eth_gasPrice"), 16)
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    network.mine()

    assert content(tx)["maxFeePerGas"] == content(tx)["maxPriorityFeePerGas"] == int(market_price * Decimal("2.5"))
    assert (content(tx)["gas"], content(tx)["chainId"]) == (PLAIN_TRANSFER_GAS, 11155111)
    assert before - network.funds == AMOUNT + fee


async def test_a_payout_to_a_new_empty_address_arrives(network: LocalEthereum) -> None:
    tx = await network.send(Transfer(None, NEW_ADDRESS, AMOUNT))
    network.mine(6)

    assert content(tx)["gas"] == NEW_ACCOUNT_GAS
    assert await network.tx_state(tx) == TxState(TxKind.CONFIRMED, 6)
    assert await network.balance(NEW_ADDRESS) == AMOUNT


async def test_the_addresses_come_from_the_standard_path_of_two_seeds(network: LocalEthereum) -> None:
    Account.enable_unaudited_hdwallet_features()

    assert network.payout_address() == "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
    assert [network.deposit_address(index) for index in (0, 1)] == [
        Account.from_mnemonic(DEPOSIT_SEED, account_path=f"m/44'/60'/0'/0/{index}").address for index in (0, 1)
    ]


async def test_a_plain_transfer_is_a_deposit_once_and_in_full(network: LocalEthereum) -> None:
    address, other = network.deposit_address(1), network.deposit_address(2)
    cursor = (await network.find_deposits([address], None)).cursor
    tx_hash = network.pay(address, AMOUNT)
    network.pay(other, AMOUNT)
    assert (await network.find_deposits([address], cursor)).deposits == []

    network.mine()
    reading = await network.find_deposits([address], cursor)
    found, cursor = reading.deposits, reading.cursor

    assert found == [Deposit(address, tx_hash, AMOUNT)]
    assert await network.find_deposits([address], cursor) == Reading([], cursor, is_complete=True, is_current=True)
    assert await network.deposit_state(found[0]) == TxState(TxKind.PENDING, 1)


async def test_failed_transfers_tokens_and_transfers_from_contracts_are_no_deposits(network: LocalEthereum) -> None:
    address, refusing, token = network.deposit_address(1), network.deposit_address(2), NEW_ADDRESS
    cursor = (await network.find_deposits([address], None)).cursor
    network.anvil.ask("anvil_setCode", CONTRACT, FORWARDING_CODE.format(address=address[2:]))
    network.anvil.ask("anvil_setCode", refusing, "0x60006000fd")
    network.anvil.ask("anvil_setCode", token, TOKEN_CODE)
    token_transfer = f"0xa9059cbb{address[2:]:0>64}{10:064x}"
    value = hex(to_wei(AMOUNT))
    sent = [
        network.anvil.ask("eth_sendTransaction", {"from": SOMEBODY, "gas": hex(400_000), **transaction})
        for transaction in ({"to": CONTRACT, "value": value}, {"to": refusing, "value": value}, {"to": token, "data": token_transfer})
    ]
    network.mine()
    receipts = [network.anvil.ask("eth_getTransactionReceipt", tx_hash) for tx_hash in sent]

    assert [receipt["status"] for receipt in receipts] == ["0x1", "0x0", "0x1"]
    assert network.held(address) == AMOUNT
    assert len(receipts[2]["logs"]) == 1
    assert (await network.find_deposits([address, refusing, token], cursor)).deposits == []


async def test_a_flood_of_tiny_transfers_in_one_block_is_read_within_the_free_rate(network: LocalEthereum) -> None:
    address, refusing, other = (network.deposit_address(index) for index in (1, 2, 3))
    network.pay(address, AMOUNT)
    network.mine()
    cursor = (await network.find_deposits([address], None)).cursor
    network.anvil.ask("anvil_setCode", refusing, "0x60006000fd")
    tiny = {"from": SOMEBODY, "value": "0x1", "gas": hex(50_000)}
    tx_hashes = network.anvil.ask_all([("eth_sendTransaction", ({**tiny, "to": to},)) for to in [address] * 300 + [refusing] * 2])
    network.mine()
    expected = network.pay(other, AMOUNT)
    network.mine()

    network.provider.units_left = UNITS_IN_10_SECONDS
    reading = await network.find_deposits([address, refusing, other], cursor)

    found = [deposit.tx_hash for deposit in reading.deposits]
    assert (sorted(found[:-1]), found[-1]) == (sorted(tx_hashes[:300]), expected)
    assert reading.is_complete


async def test_a_first_read_goes_a_hundred_blocks_back(network: LocalEthereum) -> None:
    address = network.deposit_address(1)
    network.pay(address, AMOUNT)
    network.mine()
    recent = network.pay(address, AMOUNT)
    network.mine(SETTINGS.first_read_blocks)

    found = (await network.find_deposits([address], None)).deposits

    assert [deposit.tx_hash for deposit in found] == [recent]


@pytest.mark.parametrize("from_index", [None, 1], ids=["payout", "refund"])
@pytest.mark.parametrize("code", [STACK_EXHAUSTING_CODE, GAS_BURNING_CODE], ids=["stack", "gas"])
@pytest.mark.parametrize("known", [refusals.REFUSALS, ()], ids=["listed", "unlisted"])
async def test_a_contract_that_breaks_the_estimate_is_refused_also_with_an_unlisted_answer(
    network: LocalEthereum, monkeypatch: pytest.MonkeyPatch, from_index: int | None, code: str, known: tuple[str, ...]
) -> None:
    network.pay(network.deposit_address(1), AMOUNT)
    network.mine()
    network.anvil.ask("anvil_setCode", CONTRACT, code)
    monkeypatch.setattr(refusals, "REFUSALS", known)

    with pytest.raises(RejectedError, match="cannot take the transfer" if known else "cannot take the transfer, although"):
        await network.sign(Transfer(from_index, CONTRACT, AMOUNT))


async def test_a_payout_to_a_contract_that_breaks_the_estimate_fails_after_the_retries_and_holds_nobody_back(
    stage: Stage, network: LocalEthereum, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(refusals, "REFUSALS", ())
    network.anvil.ask("anvil_setCode", CONTRACT, STACK_EXHAUSTING_CODE)

    async with stage.copy() as copy:
        failing = await stage.queue_payout(copy, **{**SOL_TO_ETH, "payout_address": CONTRACT})
        good = await stage.queue_payout(copy, **SOL_TO_ETH)
        await stage.finish(copy)
        assert (await stage.status(failing), await stage.status(good)) == ("paying_out", "completed")

        for wait in PAYMENT_LIMITS.retry_waits_seconds:
            assert await stage.status(failing) == "paying_out"
            stage.clock.advance(wait)
            await copy.pay_out("ETH")

    assert (await stage.status(failing), (await stage.read(failing))["reason"]) == ("failed", "payment_failed")
    assert len(await stage.tx_hashes()) == 1


async def test_a_swap_paid_on_time_does_not_expire_while_the_node_stands_still(stage: Stage, network: LocalEthereum) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        network.fall_behind()
        network.provider.block_age_seconds = 3600
        stage.deposit(swap)
        network.mine()
        stage.clock.advance(Config.deposit_window_seconds)

        for _ in range(2):
            await copy.find_deposits()
            assert await stage.status(swap) == "waiting_deposit"

        network.provider.block_age_seconds = 0
        network.catch_up()
        await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap)) == ("completed", [])


async def test_a_long_read_continues_where_it_was_cut_off_and_loses_nothing(network: LocalEthereum) -> None:
    address = network.deposit_address(1)
    cursor = (await network.find_deposits([address], None)).cursor
    paid: list[str] = []

    for _ in range(10):
        paid.append(network.pay(address, AMOUNT))
        network.mine(500)

    network.provider.answers_between_outages = 1500
    found, cursor, reads = await read_all(reader(network), [address], cursor)

    assert [deposit.tx_hash for deposit in found] == paid
    assert reads > 2, "One read was enough, so nothing was continued"
    assert cursor.startswith("5001:")


async def test_a_deposit_moved_by_a_reorganisation_is_found_again(network: LocalEthereum) -> None:
    address, cursor = await read_ten_blocks(network)
    lost = network.pay(address, AMOUNT)
    network.mine(5)
    reading = await network.find_deposits([address], cursor)
    found, cursor = reading.deposits, reading.cursor
    assert [deposit.tx_hash for deposit in found] == [lost]

    raw_tx = network.anvil.ask("eth_getRawTransactionByHash", lost)
    network.anvil.ask("anvil_rollback", 5)
    network.anvil.ask("anvil_dropAllTransactions")
    assert (await network.deposit_state(found[0])).kind is TxKind.UNKNOWN

    network.mine()
    network.anvil.ask("eth_sendRawTransaction", raw_tx)
    network.mine(5)
    found, _, _ = await read_all(reader(network), [address], cursor)

    assert [deposit.tx_hash for deposit in found] == [lost]
    assert await network.deposit_state(found[0]) == TxState(TxKind.PENDING, 5)


async def test_a_node_that_is_behind_takes_no_deposit_away(network: LocalEthereum) -> None:
    address, cursor = await read_ten_blocks(network)
    network.fall_behind()
    tx_hash = network.pay(address, AMOUNT)
    network.mine()
    reading = await network.find_deposits([address], cursor)
    found, cursor = reading.deposits, reading.cursor
    assert found == []

    network.catch_up()
    reading = await network.find_deposits([address], cursor)
    found, cursor = reading.deposits, reading.cursor
    assert [deposit.tx_hash for deposit in found] == [tx_hash]

    network.provider.outdated_head = 5
    assert await reader(network).read([address], cursor) == Reading([], cursor, is_complete=False, is_current=True)


async def test_a_transaction_is_dead_only_when_another_one_with_its_nonce_has_6_confirmations(network: LocalEthereum) -> None:
    ours, other = await network.sign(Transfer(None, SOMEBODY, AMOUNT)), await network.sign(Transfer(None, NEW_ADDRESS, AMOUNT))
    await network.broadcast(other)
    assert (await network.tx_state(ours)).kind is TxKind.UNKNOWN

    for _ in range(5):
        network.mine()
        assert (await network.tx_state(ours)).kind is TxKind.UNKNOWN

    network.mine()
    assert await network.tx_state(ours) == TxState(TxKind.DEAD)
    assert (await network.tx_state(other)).kind is TxKind.CONFIRMED

    for _ in range(4):
        await network.send(Transfer(None, SOMEBODY, AMOUNT))
        network.mine(9)

    assert await network.tx_state(ours) == TxState(TxKind.DEAD)


async def test_a_transaction_of_ours_that_the_node_forgot_is_not_dead(network: LocalEthereum) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    network.mine(10)
    network.provider.forgotten.add(tx.tx_hash)

    assert (await network.tx_state(tx)).kind is TxKind.UNKNOWN


async def test_a_transaction_that_failed_in_a_block_is_reverted_only_after_6_confirmations(network: LocalEthereum) -> None:
    tx = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    network.anvil.ask("anvil_setCode", SOMEBODY, "0x60006000fd")
    await network.broadcast(tx)
    states = [await network.tx_state(tx)]

    for _ in range(6):
        network.mine()
        states.append(await network.tx_state(tx))

    assert states == [*(TxState(TxKind.PENDING, count) for count in range(6)), TxState(TxKind.REVERTED, 6)]


async def test_a_reorganisation_takes_confirmations_away(network: LocalEthereum) -> None:
    network.mine(10)
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    network.mine(3)
    network.anvil.ask("anvil_reorg", 3, [])
    network.anvil.ask("anvil_dropAllTransactions")
    network.mine(8)
    assert (await network.tx_state(tx)).kind is TxKind.UNKNOWN

    await network.broadcast(tx)
    network.mine(6)
    assert await network.tx_state(tx) == TxState(TxKind.CONFIRMED, 6)


async def test_sending_again_is_no_refusal_while_the_transaction_waits_and_after_it_went_through(network: LocalEthereum) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    await network.broadcast(tx)
    network.mine()
    await network.broadcast(tx)

    assert await network.tx_state(tx) == TxState(TxKind.PENDING, 1)


async def test_missing_money_is_a_refusal_and_a_used_nonce_ends_as_dead(network: LocalEthereum) -> None:
    late, without_money = await network.sign(Transfer(None, SOMEBODY, AMOUNT)), await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    funds = network.funds
    network.funds = AMOUNT / 2

    with pytest.raises(RejectedError):
        await network.broadcast(without_money)

    network.funds = funds
    await network.send(Transfer(None, NEW_ADDRESS, AMOUNT))
    network.mine()

    await network.broadcast(late)
    network.mine(5)

    assert await network.tx_state(late) == TxState(TxKind.DEAD)


async def test_nothing_is_signed_with_a_nonce_that_the_last_transaction_used(network: LocalEthereum) -> None:
    first = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    network.fall_behind()
    network.mine()

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT, after=first.chain_data))

    network.catch_up()
    second = await network.sign(Transfer(None, SOMEBODY, AMOUNT, after=first.chain_data))
    assert (content(first)["nonce"], content(second)["nonce"]) == (0, 1)


async def test_the_next_payout_waits_for_a_node_that_does_not_know_the_last_one_yet(stage: Stage, network: LocalEthereum) -> None:
    lagging = InterferingNetwork(network)

    async with stage.copy(ETH=lagging) as copy:
        await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("ETH")
        second = await stage.queue_payout(copy, **SOL_TO_ETH)
        before_the_payout = int(network.anvil.ask("eth_blockNumber"), 16)
        network.mine()

        async def ask_a_node_that_is_behind() -> None:
            network.provider.outdated_head = before_the_payout

        lagging.before["sign"] = ask_a_node_that_is_behind
        await copy.pay_out("ETH")
        network.catch_up()

        assert len(await stage.tx_hashes()) == 1
        assert await stage.column("SELECT status || ' ' || attempts FROM payments ORDER BY id") == ["sent 0", "queued 0"]

        lagging.before.clear()
        await stage.finish(copy)

    assert await stage.status(second) == "completed"
    assert await stage.column("SELECT state FROM payment_txs") == [TxKind.CONFIRMED, TxKind.CONFIRMED]


async def test_a_transaction_the_owner_sent_from_the_wallet_keeps_its_nonce(network: LocalEthereum) -> None:
    await network.send(Transfer(None, NEW_ADDRESS, AMOUNT))
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))
    network.mine(6)

    assert content(tx)["nonce"] == 1
    assert (await network.tx_state(tx)).kind is TxKind.CONFIRMED


@pytest.mark.parametrize(
    "code", ["0x60006000fd", "0xfe", "0x5b5f56", "0x61ffff5b600190038060035700"], ids=["reverts", "burns everything", "loops", "costs a lot"]
)
async def test_a_contract_that_takes_no_plain_transfers_is_refused_before_anything_is_signed(network: LocalEthereum, code: str) -> None:
    network.anvil.ask("anvil_setCode", CONTRACT, code)

    with pytest.raises(RejectedError):
        await network.sign(Transfer(None, CONTRACT, AMOUNT))


async def test_a_wallet_without_money_for_the_amount_and_the_fee_signs_nothing(network: LocalEthereum) -> None:
    for funds in (AMOUNT / 2, AMOUNT, AMOUNT + network.fee / 2):
        network.funds = funds

        with pytest.raises(RejectedError, match="holds"):
            await network.sign(Transfer(None, SOMEBODY, AMOUNT))


async def test_a_refund_takes_the_fee_from_the_amount_and_never_goes_to_zero(network: LocalEthereum) -> None:
    address = network.deposit_address(1)
    network.pay(address, AMOUNT)
    network.mine()
    fee = network.fee

    for amount in (fee, fee / 2):
        with pytest.raises(AmountBelowFeeError):
            await network.sign(Transfer(1, SOMEBODY, amount))

    assert (await network.sign(Transfer(1, SOMEBODY, fee + Decimal("1e-18")))).amount == Decimal("1e-18")
    assert (await network.sign(Transfer(1, SOMEBODY, AMOUNT))).amount == AMOUNT - fee

    with pytest.raises(RejectedError, match="holds"):
        await network.sign(Transfer(1, SOMEBODY, AMOUNT * 2))


async def test_a_refund_records_exactly_what_arrives_also_when_the_estimate_is_too_high(network: LocalEthereum) -> None:
    address = network.deposit_address(1)
    network.pay(address, AMOUNT)
    network.mine()
    network.provider.extra_gas = NEW_ACCOUNT_GAS * 3 // 200
    tx = await network.send(Transfer(1, NEW_ADDRESS, AMOUNT))
    network.mine(6)
    gas_price = content(tx)["maxFeePerGas"]

    assert network.received(NEW_ADDRESS) == {tx.tx_hash: tx.amount}
    assert tx.amount == AMOUNT - from_wei((NEW_ACCOUNT_GAS + network.provider.extra_gas) * gas_price)
    assert await network.balance(NEW_ADDRESS) == tx.amount
    assert network.held(address) == from_wei(network.provider.extra_gas * gas_price)


async def test_the_answers_to_a_transaction_the_network_already_has_are_no_refusals(network: LocalEthereum) -> None:
    tx = await network.send(Transfer(None, SOMEBODY, AMOUNT))

    with pytest.raises(ProviderRefusalError, match=r"already known|already imported"):
        await network.provider.send(tx.raw_tx)

    await network.broadcast(tx)
    network.mine()

    with pytest.raises(ProviderRefusalError, match="nonce too low"):
        await network.provider.send(tx.raw_tx)

    await network.broadcast(tx)
    network.mine(6)
    assert network.received(SOMEBODY) == {tx.tx_hash: AMOUNT}


async def test_signing_leaves_nothing_behind(network: LocalEthereum) -> None:
    await asyncio.gather(*(network.sign(Transfer(None, SOMEBODY, AMOUNT)) for _ in range(3)))

    assert int(network.anvil.ask("eth_getTransactionCount", network.payout_address(), "pending"), 16) == 0


async def test_another_chain_is_a_wrong_network(network: LocalEthereum) -> None:
    await network.check_testnet()
    mainnet = LocalEthereum(network.anvil.url, replace(SETTINGS, chain_id=1))

    with pytest.raises(WrongNetworkError, match="11155111 instead of 1"):
        await mainnet.check_testnet()

    await mainnet.close()


async def test_a_collection_that_leaves_a_part_of_the_fee_behind_is_not_repeated(stage: Stage, network: LocalEthereum) -> None:
    network.provider.extra_gas = PLAIN_TRANSFER_GAS * 3 // 200

    async with stage.copy() as copy:
        swap, _ = await collection_sent(stage, copy)
        await stage.finish(copy)
        left = network.held(swap["deposit_address"])
        assert 0 < left < network.fee

        stage.clock.advance(3 * DAY)
        await stage.finish(copy)

    assert (await stage.column(COLLECTIONS), len(collected(stage))) == (["confirmed"], 1)
    assert network.held(swap["deposit_address"]) == left
