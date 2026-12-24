import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from interfering_network import InterferingNetwork
from local_solana import RESERVED_ADDRESS, SIGNATURE_FEE, LocalSolana, local_solana
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0, MessageV1, TransactionConfig
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, TransferParams, create_account, transfer
from solders.transaction import VersionedTransaction
from spl.token.constants import MINT_LEN, TOKEN_PROGRAM_ID
from spl.token.instructions import close_account, create_associated_token_account, get_associated_token_address, initialize_mint, mint_to
from spl.token.models import CloseAccountParams, InitializeMintParams, MintToParams

from cambista.chains.base import (
    AmountBelowFeeError,
    Deposit,
    ProviderUnavailableError,
    RejectedError,
    Transfer,
    TxKind,
    TxState,
    WrongNetworkError,
)
from cambista.chains.sol.keys import SolanaKeys
from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.network import SolanaNetwork
from cambista.chains.sol.provider import SolanaProvider
from cambista.chains.sol_address import is_sol_address
from cambista.config import SOLANA

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Sequence

    from controlled_network import ControlledNetwork
    from solders.instruction import Instruction
    from stage import Stage

    from cambista.chains.base import Cursor

pytestmark = [pytest.mark.anyio, pytest.mark.local_only]

AMOUNT = Decimal("0.01")
ONE_LAMPORT = Decimal("0.000000001")
BLOCKHASH_LIFE_SECONDS = 90


@pytest.fixture
def network(networks: dict[str, ControlledNetwork]) -> LocalSolana:
    solana = networks["SOL"]
    assert isinstance(solana, LocalSolana)

    return solana


def new_address() -> str:
    return str(Keypair().pubkey())


def move(sender: Keypair, address: str, amount: Decimal) -> Instruction:
    return transfer(TransferParams(from_pubkey=sender.pubkey(), to_pubkey=Pubkey.from_string(address), lamports=to_lamports(amount)))


def execute(network: LocalSolana, *instructions: Instruction, signers: Sequence[Keypair] = ()) -> str:
    return network.control.send(bytes(network.control.sign(instructions, [network.somebody, *signers])))[0]


def paid(network: LocalSolana, address: str, amount: Decimal = AMOUNT) -> str:
    tx_hash = network.pay(address, amount)
    network.mine()

    return tx_hash


async def sent(network: LocalSolana, order: Transfer) -> Decimal:
    tx = await network.sign(order)
    await network.broadcast(tx)
    network.mine()
    assert await network.tx_state(tx) == TxState(TxKind.CONFIRMED, 1)

    return tx.amount


def new_token(network: LocalSolana) -> Pubkey:
    payer, mint = network.somebody, Keypair()
    rent = network.control.ask("getMinimumBalanceForRentExemption", MINT_LEN)
    opening = CreateAccountParams(from_pubkey=payer.pubkey(), to_pubkey=mint.pubkey(), lamports=rent, space=MINT_LEN, owner=TOKEN_PROGRAM_ID)
    minting = InitializeMintParams(decimals=0, program_id=TOKEN_PROGRAM_ID, mint=mint.pubkey(), mint_authority=payer.pubkey())
    execute(network, create_account(opening), initialize_mint(minting), signers=[mint])

    return mint.pubkey()


@asynccontextmanager
async def another(network: LocalSolana, **settings: int) -> AsyncGenerator[LocalSolana]:
    async with local_solana(network.control.url, replace(SOLANA, **settings)) as other:
        yield other


async def read_all(network: LocalSolana, address: str, cursor: Cursor) -> list[list[Deposit]]:
    reads: list[list[Deposit]] = []

    for _ in range(20):
        found, cursor = await network.find_deposits([address], cursor)

        if not found:
            return reads

        reads.append(found)

    pytest.fail("The reads never ended")


async def test_a_payout_costs_two_and_a_half_times_the_market_fee_on_top_of_its_amount(network: LocalSolana) -> None:
    before = network.funds
    assert await sent(network, Transfer(None, new_address(), AMOUNT)) == AMOUNT
    assert before - network.funds == AMOUNT + network.fee == AMOUNT + from_lamports(int(SIGNATURE_FEE * Decimal("2.5")))


async def test_a_payout_to_a_new_address_needs_the_smallest_account_and_a_known_address_does_not(network: LocalSolana) -> None:
    receiver, smallest = new_address(), from_lamports(network.smallest_account)

    with pytest.raises(RejectedError, match="InsufficientFundsForRent"):
        await network.sign(Transfer(None, receiver, smallest - ONE_LAMPORT))

    await sent(network, Transfer(None, receiver, smallest))
    await sent(network, Transfer(None, receiver, ONE_LAMPORT))
    assert await network.balance(receiver) == smallest + ONE_LAMPORT


async def test_the_payout_wallet_never_ends_up_with_less_than_the_smallest_account(network: LocalSolana) -> None:
    smallest = from_lamports(network.smallest_account)
    network.funds = AMOUNT + network.fee + smallest - ONE_LAMPORT

    with pytest.raises(RejectedError, match="InsufficientFundsForRent"):
        await network.sign(Transfer(None, network.deposit_address(1), AMOUNT))

    await sent(network, Transfer(None, network.deposit_address(1), AMOUNT - ONE_LAMPORT))
    assert network.funds == smallest


async def test_a_wallet_without_money_for_the_amount_and_the_fee_signs_nothing(network: LocalSolana) -> None:
    for funds in (AMOUNT / 2, AMOUNT, AMOUNT + network.fee - ONE_LAMPORT):
        network.funds = funds

        with pytest.raises(RejectedError):
            await network.sign(Transfer(None, network.deposit_address(1), AMOUNT))


async def test_an_address_that_can_hold_no_money_is_refused_before_anything_is_signed(network: LocalSolana) -> None:
    with pytest.raises(RejectedError, match="ReadonlyLamportChange"):
        await network.sign(Transfer(None, RESERVED_ADDRESS, AMOUNT))


async def test_a_refund_empties_the_address_and_takes_along_what_could_not_stay(network: LocalSolana) -> None:
    address, receiver = network.deposit_address(1), new_address()
    fee, smallest = network.fee, from_lamports(network.smallest_account)

    paid(network, address)
    assert await sent(network, Transfer(1, receiver, AMOUNT)) == AMOUNT - fee
    assert network.held(address) == 0

    paid(network, address, AMOUNT + smallest - ONE_LAMPORT)
    assert await sent(network, Transfer(1, receiver, AMOUNT)) == AMOUNT + smallest - ONE_LAMPORT - fee
    assert network.held(address) == 0

    paid(network, address, AMOUNT + smallest)
    assert await sent(network, Transfer(1, receiver, AMOUNT)) == AMOUNT - fee
    assert network.held(address) == smallest

    for amount in (fee, ONE_LAMPORT):
        with pytest.raises(AmountBelowFeeError):
            await network.sign(Transfer(1, receiver, amount))


async def test_an_address_too_small_to_stay_open_after_the_fee_sends_nothing_back(network: LocalSolana) -> None:
    fee, smallest = network.fee, from_lamports(network.smallest_account)

    for index, received in ((1, smallest), (2, smallest + fee - ONE_LAMPORT)):
        paid(network, network.deposit_address(index), received)

        with pytest.raises(AmountBelowFeeError):
            await network.sign(Transfer(index, network.payout_address(), received))

    paid(network, network.deposit_address(3), smallest + fee)
    assert await sent(network, Transfer(3, network.payout_address(), smallest + fee)) == smallest


async def test_a_plain_transfer_is_a_deposit_once_and_in_full_when_it_is_finalized(network: LocalSolana) -> None:
    address, other = network.deposit_address(1), network.deposit_address(2)
    _, cursor = await network.find_deposits([address], None)
    tx_hash = network.pay(address, AMOUNT)
    network.pay(other, AMOUNT)
    assert (await network.find_deposits([address], cursor))[0] == []

    network.mine()
    found, cursor = await network.find_deposits([address], cursor)

    assert found == [Deposit(address, tx_hash, AMOUNT)]
    assert await network.deposit_state(found[0]) == TxState(TxKind.CONFIRMED, 1)
    assert (await network.find_deposits([address], cursor))[0] == []


async def test_a_first_read_finds_what_came_before_it(network: LocalSolana) -> None:
    tx_hash = paid(network, network.deposit_address(1))
    found, _ = await network.find_deposits([network.deposit_address(1)], None)

    assert [deposit.tx_hash for deposit in found] == [tx_hash]


async def test_all_the_transfers_of_one_transaction_are_one_deposit(network: LocalSolana) -> None:
    address, other = network.deposit_address(1), network.deposit_address(2)
    second = Keypair()
    _, cursor = await network.find_deposits([address, other], None)
    funding = move(network.somebody, str(second.pubkey()), Decimal(1))
    tx_hash = execute(
        network,
        funding,
        move(network.somebody, address, AMOUNT),
        move(second, address, AMOUNT * 2),
        move(network.somebody, other, AMOUNT * 5),
        signers=[second],
    )
    found, _ = await network.find_deposits([address, other], cursor)

    assert sorted(found, key=lambda deposit: deposit.amount) == [Deposit(address, tx_hash, AMOUNT * 3), Deposit(other, tx_hash, AMOUNT * 5)]


async def test_transactions_of_the_newer_versions_are_read_too(network: LocalSolana) -> None:
    address, payer = network.deposit_address(1), network.somebody
    _, cursor = await network.find_deposits([address], None)
    blockhash = Hash.from_string(network.control.ask("getLatestBlockhash", {"commitment": "finalized"})["value"]["blockhash"])
    limits = TransactionConfig(compute_unit_limit=1000, loaded_accounts_data_size_limit=100_000)
    messages = [
        MessageV0.try_compile(payer.pubkey(), [move(payer, address, AMOUNT)], [], blockhash),
        MessageV1.try_compile(payer.pubkey(), [move(payer, address, AMOUNT)], blockhash, limits),
    ]
    tx_hashes = network.control.send(*(bytes(VersionedTransaction(message, [payer])) for message in messages))
    found, _ = await network.find_deposits([address], cursor)

    assert {deposit.tx_hash for deposit in found} == set(tx_hashes)


async def test_failed_transfers_are_no_deposits(network: LocalSolana) -> None:
    address, poor = network.deposit_address(1), Keypair()
    _, cursor = await network.find_deposits([address], None)
    failed = execute(network, move(network.somebody, address, AMOUNT), move(poor, address, AMOUNT), signers=[poor])

    assert network.control.transaction(failed)["meta"]["err"] is not None
    assert (await network.find_deposits([address], cursor))[0] == []
    assert await network.deposit_state(Deposit(address, failed, AMOUNT)) == TxState(TxKind.REVERTED, 1)


async def test_tokens_and_transfers_from_programs_are_no_deposits_and_hide_none(network: LocalSolana) -> None:
    address, payer, token = network.deposit_address(1), network.somebody, new_token(network)
    owner = Pubkey.from_string(address)
    account = get_associated_token_address(owner, token)
    _, cursor = await network.find_deposits([address, str(account)], None)

    first = paid(network, str(account), from_lamports(network.smallest_account))
    created = execute(network, create_associated_token_account(payer.pubkey(), owner, token))
    execute(network, mint_to(MintToParams(program_id=TOKEN_PROGRAM_ID, mint=token, dest=account, mint_authority=payer.pubkey(), amount=5)))

    inner = network.control.transaction(created)["meta"]["innerInstructions"][0]["instructions"]
    assert "transfer" in [instruction["parsed"]["type"] for instruction in inner if instruction["program"] == "system"]

    found, cursor = await network.find_deposits([address, str(account)], cursor)
    assert [(deposit.address, deposit.tx_hash) for deposit in found] == [(str(account), first)]


async def test_a_balance_raised_by_a_program_is_no_deposit(network: LocalSolana) -> None:
    address, payer, token = network.deposit_address(1), network.somebody, new_token(network)
    account = get_associated_token_address(payer.pubkey(), token)
    closing = CloseAccountParams(program_id=TOKEN_PROGRAM_ID, account=account, dest=Pubkey.from_string(address), owner=payer.pubkey())
    _, cursor = await network.find_deposits([address], None)

    execute(network, create_associated_token_account(payer.pubkey(), payer.pubkey(), token), close_account(closing))
    assert network.held(address) > 0

    found, cursor = await network.find_deposits([address], cursor)
    assert found == []

    tx_hash = paid(network, address)
    assert (await network.find_deposits([address], cursor))[0] == [Deposit(address, tx_hash, AMOUNT)]


async def test_a_second_deposit_is_found_also_when_the_balance_went_down(network: LocalSolana) -> None:
    address = network.deposit_address(1)
    paid(network, address)
    _, cursor = await network.find_deposits([address], None)

    await sent(network, Transfer(1, new_address(), AMOUNT))
    second = paid(network, address, AMOUNT / 2)
    found, _ = await network.find_deposits([address], cursor)

    assert found == [Deposit(address, second, AMOUNT / 2)]


async def test_a_second_deposit_equal_to_what_went_out_is_found_at_the_next_full_read(network: LocalSolana) -> None:
    async with another(network, full_read_slots=10) as often:
        address = often.deposit_address(1)
        paid(often, address)
        _, cursor = await often.find_deposits([address], None)
        await sent(often, Transfer(1, new_address(), AMOUNT))
        second = paid(often, address)
        found: list[Deposit] = []

        async with asyncio.timeout(20):
            while not found:
                found, cursor = await often.find_deposits([address], cursor)

        assert found == [Deposit(address, second, AMOUNT)]


async def test_a_long_history_is_read_in_parts_and_loses_nothing(network: LocalSolana) -> None:
    async with another(network, signatures_at_once=2, transactions_at_once=2) as slow:
        address = slow.deposit_address(1)
        _, cursor = await slow.find_deposits([address], None)
        tx_hashes = [paid(slow, address) for _ in range(5)]
        reads = await read_all(slow, address, cursor)

    assert [deposit.tx_hash for read in reads for deposit in read] == tx_hashes
    assert len(reads) == 3


async def test_a_node_that_is_behind_takes_no_deposit_away(network: LocalSolana) -> None:
    address = network.deposit_address(1)
    _, cursor = await network.find_deposits([address], None)
    network.fall_behind()
    tx_hash = paid(network, address)
    found, cursor = await network.find_deposits([address], cursor)
    assert found == []

    network.catch_up()
    found, newer = await network.find_deposits([address], cursor)
    assert [deposit.tx_hash for deposit in found] == [tx_hash]

    network.fall_behind()
    paid(network, address)
    _, newest = await network.find_deposits([address], newer)
    network.catch_up()
    found, newest = await network.find_deposits([address], newest)
    assert len(found) == 1


async def test_nothing_is_signed_while_the_node_does_not_know_the_last_transaction(network: LocalSolana) -> None:
    first = await network.sign(Transfer(None, network.deposit_address(1), AMOUNT))
    await network.broadcast(first)
    network.fall_behind()
    network.mine()
    second = Transfer(None, network.deposit_address(1), AMOUNT, after=first.chain_data)

    assert (await network.tx_state(first)).kind is TxKind.UNKNOWN

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.sign(second)

    network.catch_up()
    assert (await network.sign(second)).amount == AMOUNT


async def test_the_next_payout_waits_for_a_node_that_does_not_know_the_last_one_yet(stage: Stage, network: LocalSolana) -> None:
    lagging = InterferingNetwork(network)

    async with stage.copy(SOL=lagging) as copy:
        await stage.queue_payout(copy)
        await copy.pay_out()
        second = await stage.queue_payout(copy)
        network.fall_behind()
        behind = network.provider.outdated
        network.catch_up()
        network.mine()

        async def ask_a_node_that_is_behind() -> None:
            network.provider.outdated = behind

        lagging.before["sign"] = ask_a_node_that_is_behind
        await copy.pay_out()
        network.catch_up()

        assert await stage.column("SELECT status || ' ' || attempts FROM payments ORDER BY id") == ["confirmed 0", "queued 0"]

        lagging.before.clear()
        await stage.finish(copy)

    assert await stage.status(second) == "completed"
    assert await stage.column("SELECT state FROM payment_txs") == [TxKind.CONFIRMED, TxKind.CONFIRMED]


async def test_a_transfer_that_failed_in_a_block_is_reverted_when_it_is_finalized(network: LocalSolana) -> None:
    tx = await network.sign(Transfer(None, network.deposit_address(1), AMOUNT))
    await network.broadcast(tx)
    network.funds = AMOUNT / 2
    network.mine()

    assert await network.tx_state(tx) == TxState(TxKind.REVERTED, 1)


async def test_a_real_node_takes_a_transaction_once_and_refuses_one_without_money(network: LocalSolana) -> None:
    direct = SolanaNetwork(
        SolanaProvider(network.control.url, SOLANA.call_seconds), network.payout_keys, network.deposit_keys, is_sol_address, network.settings
    )
    receiver = network.deposit_address(1)
    tx, without_money = [await direct.sign(Transfer(None, receiver, amount)) for amount in (AMOUNT, AMOUNT * 2)]
    await direct.broadcast(tx)
    network.control.wait_for([tx.tx_hash])
    await direct.broadcast(tx)
    network.funds = AMOUNT

    with pytest.raises(RejectedError):
        await direct.broadcast(without_money)

    assert await direct.tx_state(tx) == TxState(TxKind.CONFIRMED, 1)
    assert await direct.balance(receiver) == AMOUNT
    await direct.close()


async def test_signing_leaves_nothing_behind(network: LocalSolana) -> None:
    before = network.funds
    signed = await asyncio.gather(*(network.sign(Transfer(None, network.deposit_address(1), AMOUNT)) for _ in range(3)))
    network.mine()

    assert (network.funds, network.provider.waiting) == (before, {})
    assert {(await network.tx_state(tx)).kind for tx in signed} == {TxKind.UNKNOWN}


async def test_another_cluster_is_a_wrong_network(network: LocalSolana) -> None:
    await network.check_testnet()
    keys = SolanaKeys("PAYOUT_SEED", "test test test test test test test test test test test junk")
    devnet = SolanaNetwork(SolanaProvider(network.control.url, SOLANA.call_seconds), keys, keys, is_sol_address, SOLANA)

    with pytest.raises(WrongNetworkError, match=f"instead of {SOLANA.genesis_hash}"):
        await devnet.check_testnet()

    await devnet.close()


async def test_an_expired_payout_fails_the_swap_and_is_never_signed_or_paid_again(stage: Stage, network: LocalSolana) -> None:
    async with another(network, expiry_margin_blocks=5) as impatient, stage.copy(SOL=impatient) as copy:
        arrived = await impatient.sign(Transfer(None, impatient.deposit_address(1), AMOUNT))
        await impatient.broadcast(arrived)
        impatient.mine()
        swap = await stage.queue_payout(copy)
        await copy.pay_out()
        [tx_hash] = await stage.tx_hashes()
        raw_tx = impatient.provider.waiting[str(tx_hash)]
        impatient.forget(str(tx_hash))
        deadline = time.monotonic() + BLOCKHASH_LIFE_SECONDS

        while await stage.status(swap) == "paying_out" and time.monotonic() < deadline:
            await copy.pay_out()
            impatient.forget(str(tx_hash))
            await asyncio.sleep(0.5)

        assert (await stage.read(swap))["reason"] == "payment_failed"
        assert await stage.column("SELECT state FROM payment_txs") == [TxKind.DEAD]
        assert await impatient.tx_state(arrived) == TxState(TxKind.CONFIRMED, 1)

        impatient.provider.waiting[str(tx_hash)] = raw_tx

        with pytest.raises(ProviderUnavailableError, match="BlockhashNotFound"):
            await SolanaNetwork.broadcast(impatient, replace(arrived, raw_tx=raw_tx))

        await stage.finish(copy)
        assert impatient.received(swap["payout_address"]) == {}

    assert await stage.tx_hashes() == [tx_hash]
