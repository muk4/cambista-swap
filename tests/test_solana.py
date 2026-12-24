import asyncio
import time
from base64 import b64encode
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from itertools import batched
from typing import TYPE_CHECKING

import pytest
from interfering_network import InterferingNetwork
from local_solana import SIGNATURE_FEE, LocalSolana, local_solana
from paid_from import PaidFrom, unpaid
from solana_control import FINALIZED
from solders.compute_budget import set_compute_unit_limit
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0, MessageV1, TransactionConfig
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, TransferParams, create_account, transfer
from solders.transaction import VersionedTransaction
from spl.token.constants import MINT_LEN, TOKEN_PROGRAM_ID
from spl.token.instructions import close_account, create_associated_token_account, get_associated_token_address, initialize_mint, mint_to
from spl.token.models import CloseAccountParams, InitializeMintParams, MintToParams
from swapping import SOL_TO_ETH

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
from cambista.chains.sol import refusal
from cambista.chains.sol.deposit_reader import CLOCK
from cambista.chains.sol.keys import SolanaKeys
from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.network import SolanaNetwork
from cambista.chains.sol.provider import SolanaProvider
from cambista.chains.sol_address import is_sol_address
from cambista.config import SOLANA

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Sequence

    from controlled_network import ControlledNetwork
    from lagging_solana import Snapshot
    from solders.instruction import Instruction
    from stage import Copy, Stage

    from cambista.chains.base import Cursor, Reading

pytestmark = [pytest.mark.anyio, pytest.mark.local_only]

AMOUNT = Decimal("0.01")
ONE_LAMPORT = Decimal("0.000000001")
NOTHING = Decimal(0)
BLOCKHASH_LIFE_SECONDS = 180
STATUSES_AT_ONCE = 256
REFUSING_RECEIVERS = {
    "system program": "11111111111111111111111111111111",
    "compute budget program": "ComputeBudget111111111111111111111111111111",
    "vote program": "Vote111111111111111111111111111111111111111",
    "stake program": "Stake11111111111111111111111111111111111111",
    "config program": "Config1111111111111111111111111111111111111",
    "upgradeable loader": "BPFLoaderUpgradeab1e11111111111111111111111",
    "native loader": "NativeLoader1111111111111111111111111111111",
    "signature check": "Ed25519SigVerify111111111111111111111111111",
    "clock": CLOCK,
    "instructions": "Sysvar1nstructions1111111111111111111111111",
    "sysvar owner": "Sysvar1111111111111111111111111111111111111",
}
STRANGE_RECEIVERS = {
    "token program": str(TOKEN_PROGRAM_ID),
    "wrapped SOL": "So11111111111111111111111111111111111111112",
    "incinerator": "1nc1nerator11111111111111111111111111111111",
    "off the curve": str(Pubkey.find_program_address([b"cambista"], TOKEN_PROGRAM_ID)[0]),
}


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


def send_together(network: LocalSolana, address: str, transfers: int, amount: Decimal = ONE_LAMPORT) -> list[str]:
    instructions = [[set_compute_unit_limit(1000 + number), move(network.somebody, address, amount)] for number in range(transfers)]
    signed = [bytes(network.control.sign(both, [network.somebody])) for both in instructions]
    settings = {"encoding": "base64", "skipPreflight": True}
    questions = [("sendTransaction", (b64encode(tx).decode(), settings)) for tx in signed]

    return [signature for some in batched(questions, 50, strict=False) for signature in network.control.ask_all([*some])]


def flood(network: LocalSolana, address: str, transfers: int = 300, amount: Decimal = ONE_LAMPORT) -> None:
    signatures = send_together(network, address, transfers, amount)

    for some in batched(signatures, STATUSES_AT_ONCE, strict=False):
        network.control.wait_for(some)

    slots = [row["slot"] for row in network.control.ask("getSignaturesForAddress", address, FINALIZED)]
    assert len(slots) > transfers
    assert max(slots.count(slot) for slot in slots) > SOLANA.requests_for_address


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


async def read_all(network: LocalSolana, addresses: Sequence[str], cursor: Cursor | None) -> list[Reading]:
    reads: list[Reading] = []

    for _ in range(20):
        reads.append(await network.find_deposits(unpaid(*addresses), cursor))
        cursor = reads[-1].cursor

        if reads[-1].is_complete:
            return reads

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


@pytest.mark.parametrize("address", REFUSING_RECEIVERS.values(), ids=REFUSING_RECEIVERS)
async def test_an_address_that_can_hold_no_money_is_refused_before_anything_is_signed(network: LocalSolana, address: str) -> None:
    with pytest.raises(RejectedError, match="ReadonlyLamportChange"):
        await network.sign(Transfer(None, address, AMOUNT))


@pytest.mark.parametrize("from_index", [None, 1], ids=["payout", "refund"])
async def test_an_address_refused_for_an_unlisted_reason_uses_up_an_attempt_too(
    network: LocalSolana, monkeypatch: pytest.MonkeyPatch, from_index: int | None
) -> None:
    paid(network, network.deposit_address(1))
    monkeypatch.setattr(refusal, "REFUSALS", set[str]())

    with pytest.raises(RejectedError, match=f"Only a transfer to {CLOCK} cannot be checked"):
        await network.sign(Transfer(from_index, CLOCK, AMOUNT))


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


async def test_a_transfer_is_a_deposit_once_and_only_when_it_is_finalized(network: LocalSolana) -> None:
    address, amount = network.deposit_address(1), AMOUNT + ONE_LAMPORT
    network.pay(address, amount)
    reading = await network.find_deposits(unpaid(address), None)
    waiting, cursor = reading.deposits, reading.cursor
    network.mine()
    reading = await network.find_deposits(unpaid(address), cursor)
    arrived, cursor = reading.deposits, reading.cursor
    again = (await network.find_deposits(unpaid(address), cursor)).deposits

    assert (waiting, [deposit.amount for deposit in arrived], again) == ([], [amount], [])
    assert await network.deposit_state(arrived[0]) == TxState(TxKind.CONFIRMED, 1)


async def test_a_first_read_finds_what_came_before_it(network: LocalSolana) -> None:
    tx_hash = paid(network, network.deposit_address(1))
    found = (await network.find_deposits(unpaid(network.deposit_address(1)), None)).deposits

    assert [deposit.tx_hash for deposit in found] == [tx_hash]


async def test_all_the_transfers_of_one_transaction_are_one_deposit(network: LocalSolana) -> None:
    address, other = network.deposit_address(1), network.deposit_address(2)
    second = Keypair()
    cursor = (await network.find_deposits(unpaid(address, other), None)).cursor
    funding = move(network.somebody, str(second.pubkey()), Decimal(1))
    tx_hash = execute(
        network,
        funding,
        move(network.somebody, address, AMOUNT),
        move(second, address, AMOUNT * 2),
        move(network.somebody, other, AMOUNT * 5),
        signers=[second],
    )
    found = (await network.find_deposits(unpaid(address, other), cursor)).deposits

    assert sorted(found, key=lambda deposit: deposit.amount) == [Deposit(address, tx_hash, AMOUNT * 3), Deposit(other, tx_hash, AMOUNT * 5)]


async def test_transactions_of_the_newer_versions_are_read_too(network: LocalSolana) -> None:
    address, payer = network.deposit_address(1), network.somebody
    cursor = (await network.find_deposits(unpaid(address), None)).cursor
    blockhash = Hash.from_string(network.control.ask("getLatestBlockhash", {"commitment": "finalized"})["value"]["blockhash"])
    limits = TransactionConfig(compute_unit_limit=1000, loaded_accounts_data_size_limit=100_000)
    messages = [
        MessageV0.try_compile(payer.pubkey(), [move(payer, address, AMOUNT)], [], blockhash),
        MessageV1.try_compile(payer.pubkey(), [move(payer, address, AMOUNT)], blockhash, limits),
    ]
    tx_hashes = network.control.send(*(bytes(VersionedTransaction(message, [payer])) for message in messages))
    found = (await network.find_deposits(unpaid(address), cursor)).deposits

    assert {deposit.tx_hash for deposit in found} == set(tx_hashes)


async def test_failed_transfers_are_no_deposits(network: LocalSolana) -> None:
    address, poor = network.deposit_address(1), Keypair()
    cursor = (await network.find_deposits(unpaid(address), None)).cursor
    failed = execute(network, move(network.somebody, address, AMOUNT), move(poor, address, AMOUNT), signers=[poor])

    assert network.control.transaction(failed)["meta"]["err"] is not None
    assert (await network.find_deposits(unpaid(address), cursor)).deposits == []
    assert await network.deposit_state(Deposit(address, failed, AMOUNT)) == TxState(TxKind.REVERTED, 1)


async def test_tokens_and_transfers_from_programs_are_no_deposits_and_hide_none(network: LocalSolana) -> None:
    address, payer, token = network.deposit_address(1), network.somebody, new_token(network)
    owner = Pubkey.from_string(address)
    account = get_associated_token_address(owner, token)
    cursor = (await network.find_deposits(unpaid(address, str(account)), None)).cursor

    first = paid(network, str(account), from_lamports(network.smallest_account))
    created = execute(network, create_associated_token_account(payer.pubkey(), owner, token))
    execute(network, mint_to(MintToParams(program_id=TOKEN_PROGRAM_ID, mint=token, dest=account, mint_authority=payer.pubkey(), amount=5)))

    inner = network.control.transaction(created)["meta"]["innerInstructions"][0]["instructions"]
    assert "transfer" in [instruction["parsed"]["type"] for instruction in inner if instruction["program"] == "system"]

    reading = await network.find_deposits(unpaid(address, str(account)), cursor)
    found, cursor = reading.deposits, reading.cursor
    assert [(deposit.address, deposit.tx_hash) for deposit in found] == [(str(account), first)]


async def test_a_balance_raised_by_a_program_is_no_deposit(network: LocalSolana) -> None:
    address, payer, token = network.deposit_address(1), network.somebody, new_token(network)
    account = get_associated_token_address(payer.pubkey(), token)
    closing = CloseAccountParams(program_id=TOKEN_PROGRAM_ID, account=account, dest=Pubkey.from_string(address), owner=payer.pubkey())
    cursor = (await network.find_deposits(unpaid(address), None)).cursor

    execute(network, create_associated_token_account(payer.pubkey(), payer.pubkey(), token), close_account(closing))
    assert network.held(address) > 0

    reading = await network.find_deposits(unpaid(address), cursor)
    found, cursor = reading.deposits, reading.cursor
    assert found == []

    tx_hash = paid(network, address)
    assert (await network.find_deposits(unpaid(address), cursor)).deposits == [Deposit(address, tx_hash, AMOUNT)]


@pytest.mark.parametrize("amount", [AMOUNT / 2, AMOUNT, AMOUNT * 2], ids=["balance down", "balance the same", "balance up"])
async def test_a_second_deposit_after_a_refund_is_found_whatever_the_balance_did(network: LocalSolana, amount: Decimal) -> None:
    address = network.deposit_address(1)
    paid(network, address)
    cursor = (await network.find_deposits(unpaid(address), None)).cursor

    refund = await network.sign(Transfer(1, new_address(), AMOUNT))
    await network.broadcast(refund)
    network.mine()
    second = paid(network, address, amount)
    found = (await network.find_deposits(PaidFrom({address: [refund.tx_hash]}), cursor)).deposits

    assert found == [Deposit(address, second, amount)]


async def test_a_long_history_is_read_in_parts_and_loses_nothing(network: LocalSolana) -> None:
    async with another(network, signatures_at_once=2, requests_for_address=3) as slow:
        address = slow.deposit_address(1)
        cursor = (await slow.find_deposits(unpaid(address), None)).cursor
        tx_hashes = [paid(slow, address) for _ in range(5)]
        reads = await read_all(slow, [address], cursor)

    assert [deposit.tx_hash for read in reads for deposit in read.deposits] == tx_hashes
    assert len(reads) > 3


async def test_a_node_that_is_behind_takes_no_deposit_away(network: LocalSolana) -> None:
    address = network.deposit_address(1)
    cursor = (await network.find_deposits(unpaid(address), None)).cursor
    network.fall_behind()
    tx_hash = paid(network, address)
    behind = await network.find_deposits(unpaid(address), cursor)
    assert behind.deposits == []

    network.catch_up()
    caught_up = await network.find_deposits(unpaid(address), behind.cursor)
    assert caught_up.deposits == [Deposit(address, tx_hash, AMOUNT)]

    network.fall_behind()
    later = paid(network, address)
    behind = await network.find_deposits(unpaid(address), caught_up.cursor)
    network.catch_up()
    caught_up = await network.find_deposits(unpaid(address), behind.cursor)
    assert caught_up.deposits == [Deposit(address, later, AMOUNT)]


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


async def test_a_node_that_is_behind_costs_the_next_payout_no_attempt(stage: Stage, network: LocalSolana) -> None:
    lagging = InterferingNetwork(network)
    known: list[Snapshot | None] = []

    async def is_behind() -> None:
        network.provider.outdated = known[0]

    async with stage.copy(SOL=lagging) as copy:
        for _ in range(2):
            await stage.queue_payout(copy)

        await copy.pay_out()
        network.fall_behind()
        known.append(network.provider.outdated)
        lagging.before["sign"] = is_behind
        network.catch_up()
        network.mine()
        await copy.pay_out()
        network.catch_up()

        assert await stage.column("SELECT status || ' ' || attempts FROM payments ORDER BY id") == ["confirmed 0", "queued 0"]

        lagging.before.clear()
        await stage.finish(copy)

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


@pytest.mark.parametrize("address", STRANGE_RECEIVERS.values(), ids=STRANGE_RECEIVERS)
async def test_a_strange_address_that_can_hold_money_is_paid(network: LocalSolana, address: str) -> None:
    tx = await network.sign(Transfer(None, address, AMOUNT))
    await network.broadcast(tx)
    network.mine()

    assert (await network.tx_state(tx)).kind is TxKind.CONFIRMED


async def test_a_read_of_a_working_validator_is_complete_and_recent(network: LocalSolana) -> None:
    reading = await network.find_deposits(unpaid(network.deposit_address(1)), None)
    clock = network.control.ask("getAccountInfo", CLOCK, {**FINALIZED, "encoding": "jsonParsed"})["value"]["data"]["parsed"]["info"]

    assert reading.is_complete
    assert abs(time.time() - clock["unixTimestamp"]) < SOLANA.newest_slot_seconds / 2


async def find_beside_a_flood(stage: Stage, network: LocalSolana, copy: Copy, flooded: dict[str, str], honest: dict[str, str]) -> None:
    flood(network, flooded["deposit_address"])
    stage.deposit(honest)
    network.mine()
    await copy.find_deposits("SOL")

    assert await stage.status(honest) == "paying_out"


async def test_a_flood_of_one_address_holds_back_no_other_swap(stage: Stage, network: LocalSolana) -> None:
    flooded, honest = await stage.create(**SOL_TO_ETH), await stage.create(**SOL_TO_ETH)
    paid(network, flooded["deposit_address"], from_lamports(network.smallest_account))

    async with stage.copy() as copy:
        await find_beside_a_flood(stage, network, copy, flooded, honest)
        await stage.finish(copy, passes=6)

    assert (await stage.status(honest), stage.paid_out(honest)) == ("completed", [honest["payout_amount"]])
    assert (await stage.status(flooded), (await stage.read(flooded))["reason"]) == ("failed", "below_fee")


async def test_the_same_amount_sent_again_while_its_refund_goes_out_goes_back_too(stage: Stage, network: LocalSolana) -> None:
    swap = await stage.create(**SOL_TO_ETH)
    stage.deposit(swap)

    async with stage.copy() as copy:
        await stage.finish(copy)
        flood(network, swap["deposit_address"], 150, NOTHING)
        paid(network, swap["deposit_address"])
        await stage.finish(copy)
        paid(network, swap["deposit_address"])
        await copy.find_deposits("SOL")
        await copy.pay_out("SOL")
        network.mine()
        flood(network, swap["deposit_address"], 150, NOTHING)
        paid(network, swap["deposit_address"])

    async with stage.copy() as restarted:
        await stage.finish(restarted, passes=6)

    assert stage.refunded(swap) == [format((AMOUNT - network.fee).normalize(), "f")] * 3


async def test_a_flood_of_deposits_gives_ten_refunds_one_payout_and_one_notice(stage: Stage, network: LocalSolana) -> None:
    flooded, honest = await stage.create(**SOL_TO_ETH), await stage.create(**SOL_TO_ETH)
    stage.deposit(flooded)
    network.mine()

    amounts = [AMOUNT + number * ONE_LAMPORT for number in range(14)]

    for amount in amounts:
        network.pay(flooded["deposit_address"], amount)

    network.mine()

    async with stage.copy() as copy:
        await find_beside_a_flood(stage, network, copy, flooded, honest)
        await stage.finish(copy)
        assert (await stage.status(honest), await stage.status(flooded)) == ("completed", "completed")
        assert len(await stage.tx_hashes()) < 12

        await stage.finish(copy, passes=12)

    assert (stage.paid_out(flooded), stage.paid_out(honest)) == ([honest["payout_amount"]] * 2, [honest["payout_amount"]] * 2)
    refunds = await stage.column("SELECT amount FROM payments WHERE kind = 'refund' AND status = 'confirmed'")
    returned = {Decimal(str(amount)) for amount in refunds}
    assert (len(stage.refunded(flooded)), len(returned), returned <= set(amounts)) == (10, 10, True)
    assert (await stage.log(flooded)).count("error deposit_limit") == 1
    assert [(await stage.read(swap))["leaves_further_deposits"] for swap in (flooded, honest)] == [True, False]
    assert (len(await stage.tx_hashes()), await stage.column("SELECT count(*) FROM deposits")) == (12, [12])
    assert network.held(flooded["deposit_address"]) == Decimal(flooded["deposit_amount"]) + sum(amounts) - sum(returned) + 300 * ONE_LAMPORT

    [cursor] = await stage.column("SELECT watch_cursor FROM chain_state WHERE asset = 'SOL'")
    assert (flooded["deposit_address"] in str(cursor), honest["deposit_address"] in str(cursor)) == (False, True)


async def test_a_second_deposit_among_transactions_that_only_mention_the_address_goes_back(stage: Stage, network: LocalSolana) -> None:
    async with stage.copy() as copy:
        swap = await stage.create(**SOL_TO_ETH)
        stage.deposit(swap)
        await stage.finish(copy)
        flood(network, swap["deposit_address"], 150, NOTHING)
        paid(network, swap["deposit_address"], AMOUNT)
        flood(network, swap["deposit_address"], 150, NOTHING)
        await stage.finish(copy, passes=8)

    assert (await stage.status(swap), stage.refunded(swap)) == ("completed", [format((AMOUNT - network.fee).normalize(), "f")])
    assert await stage.column("SELECT count(*) FROM deposits") == [2]


async def test_a_refund_takes_along_what_arrived_a_moment_before_it_was_signed(network: LocalSolana) -> None:
    address, receiver = network.deposit_address(1), new_address()
    paid(network, address)
    network.control.wait_for(send_together(network, address, 1), "confirmed")
    assert await sent(network, Transfer(1, receiver, AMOUNT)) == AMOUNT + ONE_LAMPORT - network.fee
    assert network.held(address) == 0
