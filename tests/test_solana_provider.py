import asyncio
import contextlib
import json
import time
from base64 import b64decode, b64encode
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

import pytest
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from paid_from import PaidFrom, unpaid
from provider_calls import every_call
from scripted_provider import API_KEY, DEVNET_GENESIS_HASH, SILENCE, TRY_LATER, Failure, ScriptedProvider, config_on, in_turn, scripted_provider
from scripted_reader import started_reader
from solders.message import Message
from solders.transaction import Transaction
from swapping import PAYOUT_SOL

from cambista.chains.base import (
    AmountBelowFeeError,
    Deposit,
    ProviderUnavailableError,
    Reading,
    RejectedError,
    SignedTx,
    Transfer,
    TxKind,
    TxState,
    WrongNetworkError,
)
from cambista.chains.sol.address_reader import AddressReader
from cambista.chains.sol.keys import SolanaKeys
from cambista.chains.sol.provider import SolanaProvider
from cambista.chains.sol.saved_progress import SavedProgress
from cambista.config import SOLANA
from cambista.main import solana_network

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from cambista.chains.sol.deposit_reader import DepositReader
    from cambista.chains.sol.network import SolanaNetwork

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
SLOT = 1000
LAST_HEIGHT = 700
DEAD_HEIGHT = LAST_HEIGHT + SOLANA.expiry_margin_blocks + 1
SIGNER = SolanaKeys("DEPOSIT_SEED", DEPOSIT_SEED).keypair(1)
SIGNATURE = str(SIGNER.sign_message(b"ours"))
OTHER_SIGNATURE = str(SIGNER.sign_message(b"other"))
SENDER = SolanaKeys("PAYOUT_SEED", PAYOUT_SEED).address(0)
DEPOSIT_ADDRESS = str(SIGNER.pubkey())
TX = SignedTx(SIGNATURE, b"\x01", {"from": SENDER, "signature": SIGNATURE, "slot": "500", "last_valid_block_height": str(LAST_HEIGHT)}, AMOUNT)
REFUND = replace(TX, chain_data={**TX.chain_data, "from": DEPOSIT_ADDRESS})
BLOCKHASH = {"blockhash": DEVNET_GENESIS_HASH, "lastValidBlockHeight": LAST_HEIGHT}
MAINNET_GENESIS_HASH = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
CALLS = every_call(SENDER, TX)
REFUSING_PROBLEMS = [
    "InsufficientFundsForFee",
    "AccountNotFound",
    {"InsufficientFundsForRent": {"account_index": 1}},
    {"InstructionError": [2, {"Custom": 1}]},
    {"InstructionError": [2, "ReadonlyLamportChange"]},
]
TEMPORARY_PROBLEMS = [
    "AccountInUse",
    "BlockhashNotFound",
    "ClusterMaintenance",
    "WouldExceedAccountDataBlockLimit",
    "WouldExceedMaxAccountCostLimit",
    "WouldExceedMaxBlockCostLimit",
]
NODE_PROBLEMS = [*TEMPORARY_PROBLEMS, "SomethingNew", {"SomethingNew": 1}]
NOT_AN_ANSWER = [
    Failure(-32000, "Unable to complete request at this time."),
    Failure(-32002, "Request timed out."),
    Failure(-32002, "Transaction simulation failed", {"err": None}),
    Failure(-32002, "Transaction simulation failed", "InsufficientFundsForFee"),
    Failure(-32004, "Block not available for slot 1000"),
    Failure(-32005, "Node is behind by 42 slots", {"numSlotsBehind": 42}),
    Failure(-32007, "Slot 1000 was skipped, or missing due to ledger jump to recent snapshot"),
    Failure(-32016, "Minimum context slot has not been reached", {"contextSlot": 990}),
    Failure(-32603, "Internal error"),
    None,
    17,
    {"value": SIGNATURE},
]


def at(slot: int, value: object) -> dict[str, object]:
    return {"context": {"slot": slot}, "value": value}


def status(level: str = "finalized", err: object = None, slot: int = 900) -> dict[str, object]:
    return at(SLOT, [{"slot": slot, "confirmations": None, "err": err, "confirmationStatus": level}])


def epoch(height: int) -> dict[str, object]:
    return {"absoluteSlot": SLOT, "blockHeight": height, "epoch": 0}


def row(signature: str, slot: int, err: object = None) -> dict[str, object]:
    return {"signature": signature, "slot": slot, "err": err}


def arrival(
    lamports: int, balance: int, address: str = DEPOSIT_ADDRESS, instruction: tuple[str, str] = ("system", "transfer"), err: object = None
) -> dict[str, object]:
    [program, kind] = instruction
    transfer = {"program": program, "parsed": {"type": kind, "info": {"source": PAYOUT_SOL, "destination": address, "lamports": lamports}}}

    return {
        "meta": {"err": err, "postBalances": [1, balance]},
        "transaction": {"message": {"accountKeys": [{"pubkey": PAYOUT_SOL}, {"pubkey": address}], "instructions": [transfer]}},
    }


def account(lamports: int, data: bytes = b"") -> dict[str, object]:
    return {"lamports": lamports, "data": [b64encode(data).decode(), "base64"]}


def clock(age_seconds: float = 0) -> dict[str, object]:
    return account(1, int(time.time() - age_seconds).to_bytes(8, "little", signed=True))


def watched(slot: int, *balances: int, age_seconds: float = 0) -> dict[str, object]:
    return at(slot, [clock(age_seconds), *(account(balance) if balance else None for balance in balances)])


def refused(problem: object) -> Failure:
    return Failure(-32002, "Transaction simulation failed", {"err": problem, "logs": []})


ANSWERS: dict[str, object] = {
    "getSlot": SLOT,
    "getEpochInfo": epoch(LAST_HEIGHT),
    "getBalance": at(SLOT, 1_000_000_000),
    "getMultipleAccounts": watched(SLOT, 0),
    "getSignatureStatuses": at(SLOT, [None]),
    "getSignaturesForAddress": [],
    "getLatestBlockhash": at(SLOT, BLOCKHASH),
    "getFeeForMessage": at(SLOT, 5000),
    "getRecentPrioritizationFees": [],
    "getMinimumBalanceForRentExemption": 890_880,
    "simulateTransaction": at(SLOT, {"err": None, "logs": []}),
    "sendTransaction": SIGNATURE,
}


@pytest.fixture
async def provider() -> AsyncIterator[ScriptedProvider]:
    async with scripted_provider(ANSWERS) as provider:
        yield provider


def reader(provider: ScriptedProvider, **settings: float) -> DepositReader:
    asked = SolanaProvider(f"{provider.url}/{API_KEY}", SOLANA.call_seconds)

    return started_reader(asked, replace(SOLANA, **settings))


def saved(slot: int, **addresses: tuple[int, int]) -> str:
    return json.dumps({"slot": slot, "addresses": {address: [[*reached, ""], 0, 0, [], []] for address, reached in addresses.items()}})


def one_of_three_has_money() -> str:
    return saved(SLOT, **{DEPOSIT_ADDRESS: (5, SLOT), SENDER: (0, SLOT), PAYOUT_SOL: (0, SLOT)})


def reached(cursor: str) -> dict[str, tuple[int, int]]:
    return {address: (progress.reached.lamports, progress.reached.slot) for address, progress in SavedProgress.read(cursor).addresses.items()}


def settings_of(provider: ScriptedProvider, method: str) -> list[Any]:
    return [question[-1] for asked, question in provider.questions if asked == method]


@pytest.fixture
async def network(provider: ScriptedProvider) -> AsyncIterator[SolanaNetwork]:
    network = solana_network(config_on(provider))

    yield network

    await network.close()


async def test_a_key_repeated_by_the_provider_is_not_passed_on(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["sendTransaction"] = Failure(-32000, f"no access for {API_KEY}")

    with pytest.raises(ProviderUnavailableError, match="no access") as caught:
        await network.broadcast(TX)

    assert API_KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("problem", "error"),
    [*((problem, RejectedError) for problem in REFUSING_PROBLEMS), *((problem, ProviderUnavailableError) for problem in NODE_PROBLEMS)],
    ids=str,
)
async def test_only_a_transfer_that_the_network_would_not_execute_is_refused(
    provider: ScriptedProvider, network: SolanaNetwork, problem: object, error: type[Exception]
) -> None:
    provider.answers |= {"sendTransaction": refused(problem), "simulateTransaction": at(SLOT, {"err": problem})}

    for call in ("broadcast", "sign"):
        with pytest.raises(error):
            await CALLS[call](network)


@pytest.mark.parametrize("answer", NOT_AN_ANSWER, ids=str)
async def test_trouble_of_the_node_while_sending_or_checking_is_no_refusal(
    provider: ScriptedProvider, network: SolanaNetwork, answer: object
) -> None:
    provider.answers |= {"sendTransaction": answer, "simulateTransaction": answer}

    for call in ("broadcast", "sign"):
        with pytest.raises(ProviderUnavailableError):
            await CALLS[call](network)


def answers_by_receiver(theirs: object, ours: object) -> Callable[..., object]:
    def answer(content: str, _: object) -> object:
        receiver = str(Transaction.from_bytes(b64decode(content)).message.account_keys[1])

        if receiver != PAYOUT_SOL:
            return ours

        return theirs() if callable(theirs) else theirs

    return answer


@pytest.mark.parametrize(
    ("simulations", "error"),
    [
        ((at(SLOT, {"err": "SomethingNew"}), at(SLOT, {"err": None})), RejectedError),
        ((at(SLOT, {"err": "SomethingNew"}), at(SLOT, {"err": {"InsufficientFundsForRent": {"account_index": 1}}})), RejectedError),
        ((at(SLOT, {"err": "SomethingNew"}), at(SLOT, {"err": "SomethingNew"})), ProviderUnavailableError),
        ((Failure(-32603, "Internal error"), at(SLOT, {"err": None})), RejectedError),
        ((Failure(-32603, "Internal error"), Failure(-32603, "Internal error")), ProviderUnavailableError),
        ((None, at(SLOT, {"err": None})), RejectedError),
        ((at(SLOT, {"err": "BlockhashNotFound"}), at(SLOT, {"err": None})), ProviderUnavailableError),
        ((at(SLOT - 1, {"err": None}), at(SLOT, {"err": None})), ProviderUnavailableError),
        ((Failure(-32005, "Node is behind by 42 slots"), at(SLOT, {"err": None})), ProviderUnavailableError),
        ((Failure(-32016, "Minimum context slot has not been reached"), at(SLOT, {"err": None})), ProviderUnavailableError),
    ],
    ids=str,
)
@pytest.mark.parametrize("from_index", [None, 1], ids=["payout", "refund"])
async def test_an_address_that_breaks_the_check_is_at_fault_only_when_our_own_passes_it(
    provider: ScriptedProvider, network: SolanaNetwork, from_index: int | None, simulations: tuple[object, object], error: type[Exception]
) -> None:
    provider.answers["simulateTransaction"] = answers_by_receiver(*simulations)

    with pytest.raises(error):
        await network.sign(Transfer(from_index, PAYOUT_SOL, AMOUNT))


@pytest.mark.parametrize(
    "answer",
    [*TRY_LATER, *(at(SLOT, {"err": problem}) for problem in TEMPORARY_PROBLEMS)],
    ids=str,
)
@pytest.mark.parametrize("from_index", [None, 1], ids=["payout", "refund"])
async def test_an_answer_to_try_later_never_blames_the_receiver(
    provider: ScriptedProvider, network: SolanaNetwork, from_index: int | None, answer: object
) -> None:
    for answers, asked in (([answer], 1), ([at(SLOT, {"err": "SomethingNew"}), answer], 3)):
        provider.asked.clear()
        provider.answers["simulateTransaction"] = answers_by_receiver(in_turn(*answers), at(SLOT, {"err": None}))

        with pytest.raises(ProviderUnavailableError):
            await network.sign(Transfer(from_index, PAYOUT_SOL, AMOUNT))

        assert provider.asked["simulateTransaction"] == asked


@pytest.mark.parametrize("answer", TRY_LATER, ids=str)
async def test_an_answer_to_try_later_is_no_refusal_of_a_sent_transaction(provider: ScriptedProvider, network: SolanaNetwork, answer: object) -> None:
    provider.answers["sendTransaction"] = answer

    with pytest.raises(ProviderUnavailableError):
        await network.broadcast(TX)


async def test_an_address_whose_check_never_ends_uses_up_an_attempt(provider: ScriptedProvider) -> None:
    network = solana_network(config_on(provider, check_seconds=1))
    provider.answers["simulateTransaction"] = answers_by_receiver(SILENCE, at(SLOT, {"err": None}))

    with pytest.raises(RejectedError, match=PAYOUT_SOL):
        await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT))

    await network.close()


async def test_one_unknown_answer_to_the_check_is_asked_again(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["simulateTransaction"] = in_turn(Failure(-32603, "Internal error"), at(SLOT, {"err": None}))

    assert (await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT))).amount == AMOUNT
    assert provider.asked["simulateTransaction"] == 3


async def test_a_node_that_falls_behind_between_two_checks_blames_nobody(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    theirs = in_turn(at(SLOT, {"err": "SomethingNew"}), at(SLOT, {"err": "BlockhashNotFound"}))
    provider.answers["simulateTransaction"] = answers_by_receiver(theirs, at(SLOT, {"err": None}))

    with pytest.raises(ProviderUnavailableError):
        await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT))


@pytest.mark.parametrize("problem", [REFUSING_PROBLEMS[0], "BlockhashNotFound"], ids=str)
async def test_a_clear_answer_to_the_check_is_not_asked_again(provider: ScriptedProvider, network: SolanaNetwork, problem: object) -> None:
    provider.answers["simulateTransaction"] = at(SLOT, {"err": problem})

    with pytest.raises((RejectedError, ProviderUnavailableError)):
        await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT))

    assert provider.asked["simulateTransaction"] == 1


async def test_the_fee_does_not_depend_on_the_address_somebody_gave(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    await network.sign(Transfer(1, PAYOUT_SOL, AMOUNT))
    [asked] = [question[0] for method, question in provider.questions if method == "getFeeForMessage"]
    keys = Message.from_bytes(b64decode(str(asked))).account_keys

    assert {DEPOSIT_ADDRESS, SENDER} <= {str(key) for key in keys}
    assert PAYOUT_SOL not in {str(key) for key in keys}


async def test_a_transaction_the_network_already_has_is_no_refusal(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["sendTransaction"] = refused("AlreadyProcessed")

    await network.broadcast(TX)


async def test_a_lost_answer_to_a_sent_transaction_does_not_say_that_nothing_was_sent(provider: ScriptedProvider) -> None:
    network = solana_network(config_on(provider, seconds=1))
    provider.is_silent = True

    with pytest.raises(ProviderUnavailableError, match=r"^The provider did not answer in 1 seconds$"):
        await network.broadcast(TX)

    provider.is_silent = False
    provider.answers["getSignatureStatuses"] = status()
    assert await network.tx_state(TX) == TxState(TxKind.CONFIRMED, 1)
    await network.close()


async def test_a_transaction_is_sent_only_through_a_node_that_knows_the_slot_it_was_signed_at(
    provider: ScriptedProvider, network: SolanaNetwork
) -> None:
    await network.broadcast(TX)

    assert settings_of(provider, "sendTransaction") == [{"encoding": "base64", "preflightCommitment": "confirmed", "minContextSlot": 500}]


@pytest.mark.parametrize(
    ("known", "state"),
    [
        (status("processed"), TxState(TxKind.PENDING, 0)),
        (status("confirmed"), TxState(TxKind.PENDING, 0)),
        (status("confirmed", {"InstructionError": [2, {"Custom": 1}]}), TxState(TxKind.PENDING, 0)),
        (status("finalized"), TxState(TxKind.CONFIRMED, 1)),
        (status("finalized", {"InstructionError": [2, {"Custom": 1}]}), TxState(TxKind.REVERTED, 1)),
        (at(SLOT, [None]), TxState(TxKind.UNKNOWN)),
    ],
)
async def test_only_the_finalized_level_confirms(provider: ScriptedProvider, network: SolanaNetwork, known: object, state: TxState) -> None:
    provider.answers["getSignatureStatuses"] = known

    assert await network.tx_state(TX) == state
    assert await network.deposit_state(Deposit(DEPOSIT_ADDRESS, SIGNATURE, AMOUNT)) == state


async def test_an_expired_transaction_that_is_nowhere_in_the_whole_history_is_dead(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), "getSignaturesForAddress": [row(OTHER_SIGNATURE, 900), row(OTHER_SIGNATURE, 400)]}

    assert await network.tx_state(TX) == TxState(TxKind.DEAD)
    assert settings_of(provider, "getEpochInfo") == [{"commitment": "finalized"}]
    assert settings_of(provider, "getSignatureStatuses") == [
        {"searchTransactionHistory": True},
        {"searchTransactionHistory": True, "commitment": "finalized", "minContextSlot": SLOT},
    ]
    assert settings_of(provider, "getSignaturesForAddress") == [{"commitment": "finalized", "minContextSlot": SLOT, "limit": 1000}]


@pytest.mark.parametrize(
    "answers",
    [
        {"getEpochInfo": epoch(DEAD_HEIGHT - 1)},
        {"getSignaturesForAddress": [row(OTHER_SIGNATURE, 950), row(SIGNATURE, 900)]},
        {"getSignaturesForAddress": [row(SIGNATURE, 900, {"InstructionError": [2, {"Custom": 1}]})]},
    ],
    ids=["the margin has not passed", "it is in the history of the wallet", "it failed and is in the history of the wallet"],
)
async def test_a_transaction_is_not_dead_when_one_check_is_missing(
    provider: ScriptedProvider, network: SolanaNetwork, answers: dict[str, object]
) -> None:
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), **answers}

    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)


async def test_a_transaction_that_appears_at_the_second_look_is_not_dead(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), "getSignatureStatuses": in_turn(at(SLOT, [None]), status())}

    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)


async def test_a_second_look_at_a_node_that_is_behind_says_nothing(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), "getSignatureStatuses": in_turn(at(SLOT, [None]), at(SLOT - 1, [None]))}

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.tx_state(TX)


@pytest.mark.parametrize("method", ["getEpochInfo", "getSignatureStatuses", "getSignaturesForAddress"])
@pytest.mark.parametrize("answer", [Failure(-32000, "Request timed out."), Failure(-32016, "behind"), None, {}, 1], ids=str)
async def test_a_read_error_is_never_a_dead_transaction(provider: ScriptedProvider, network: SolanaNetwork, method: str, answer: object) -> None:
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), method: answer}

    with pytest.raises(ProviderUnavailableError):
        await network.tx_state(TX)


async def test_a_balance_from_before_the_last_confirmed_transaction_is_not_believed(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["getSignatureStatuses"] = status(slot=SLOT + 5)
    assert await network.balance(SENDER) == 1
    assert (await network.tx_state(TX)).kind is TxKind.CONFIRMED

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.balance(SENDER)

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT))

    provider.answers["getBalance"] = at(SLOT + 5, 990_000_000)
    assert await network.balance(SENDER) == Decimal("0.99")


async def test_an_older_transaction_confirmed_later_does_not_let_a_balance_from_before_the_newest_one_count(
    provider: ScriptedProvider, network: SolanaNetwork
) -> None:
    for slot in (SLOT + 5, SLOT - 100):
        provider.answers["getSignatureStatuses"] = status(slot=slot)
        assert (await network.tx_state(TX)).kind is TxKind.CONFIRMED

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.balance(SENDER)


@pytest.mark.parametrize("known", [status("processed"), status("confirmed"), at(SLOT, [None])])
async def test_nothing_is_signed_while_the_end_of_the_last_transaction_is_not_known(
    provider: ScriptedProvider, network: SolanaNetwork, known: object
) -> None:
    provider.answers["getSignatureStatuses"] = known

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT, after=TX.chain_data))

    provider.answers |= {"getSignatureStatuses": at(SLOT, [None]), "getEpochInfo": epoch(DEAD_HEIGHT)}
    assert (await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT, after=TX.chain_data))).amount == AMOUNT


async def test_everything_a_signature_needs_comes_from_after_the_last_transaction(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["getSignatureStatuses"] = status(slot=SLOT + 1)

    with pytest.raises(ProviderUnavailableError, match="getLatestBlockhash was answered at slot 1000, before slot 1001"):
        await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT, after=TX.chain_data))


async def test_the_fee_is_two_and_a_half_times_the_market_one_and_goes_to_the_priority(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["getRecentPrioritizationFees"] = [
        {"slot": slot, "prioritizationFee": fee} for slot, fee in ((1, 0), (2, 3_000_000), (3, 9_000_000))
    ]
    refund = await network.sign(Transfer(1, PAYOUT_SOL, Decimal(1)))
    content = Transaction.from_bytes(refund.raw_tx).message.instructions

    assert refund.amount == 1 - Decimal("0.000020000")
    assert int.from_bytes(content[0].data[1:], "little") == SOLANA.compute_units
    assert int.from_bytes(content[1].data[1:], "little") * SOLANA.compute_units == 15_000 * 1_000_000


async def test_the_smallest_account_comes_from_the_network_and_what_cannot_stay_goes_back_too(
    provider: ScriptedProvider, network: SolanaNetwork
) -> None:
    provider.answers["getMinimumBalanceForRentExemption"] = 329_600
    fee = Decimal("0.0000125")

    for left_lamports, sent in ((329_600, AMOUNT - fee), (329_599, AMOUNT - fee + Decimal("0.000329599")), (0, AMOUNT - fee)):
        provider.answers["getBalance"] = at(SLOT, 10_000_000 + left_lamports)
        assert (await network.sign(Transfer(1, PAYOUT_SOL, AMOUNT))).amount == sent


async def test_a_refund_never_goes_to_zero_and_never_takes_more_than_the_address_holds(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    for amount in ("0.0000125", "0.000000001"):
        with pytest.raises(AmountBelowFeeError):
            await network.sign(Transfer(1, PAYOUT_SOL, Decimal(amount)))

    provider.answers["getBalance"] = at(SLOT, 890_880 + 12_499)

    with pytest.raises(AmountBelowFeeError):
        await network.sign(Transfer(1, PAYOUT_SOL, Decimal("0.0009")))

    provider.answers["getBalance"] = at(SLOT, 1_000_000_000)
    assert (await network.sign(Transfer(1, PAYOUT_SOL, Decimal("0.000012501")))).amount == Decimal("0.000000001")

    for from_index in (None, 1):
        with pytest.raises(RejectedError, match="holds"):
            await network.sign(Transfer(from_index, PAYOUT_SOL, Decimal("1.000000001")))


async def test_only_an_unsigned_transaction_is_simulated(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    tx = await network.sign(Transfer(None, PAYOUT_SOL, AMOUNT))
    [question] = [question for method, question in provider.questions if method == "simulateTransaction"]
    simulated = Transaction.from_bytes(b64decode(str(question[0])))
    signed = Transaction.from_bytes(tx.raw_tx)

    assert set(simulated.verify_with_results()) == {False}
    assert signed.verify_with_results() == [True]
    assert bytes(simulated.message) == bytes(signed.message)
    assert provider.asked["sendTransaction"] == 0


async def test_another_cluster_is_a_wrong_network(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    await network.check_testnet()
    provider.answers["getGenesisHash"] = MAINNET_GENESIS_HASH

    with pytest.raises(WrongNetworkError, match=f"{MAINNET_GENESIS_HASH} instead of {DEVNET_GENESIS_HASH}"):
        await network.check_testnet()


async def test_calls_that_ran_out_of_time_do_not_stop_the_later_ones(provider: ScriptedProvider) -> None:
    network = solana_network(config_on(provider, seconds=1))
    provider.is_silent = True
    given_up = await asyncio.gather(*(network.check_testnet() for _ in range(200)), return_exceptions=True)
    assert {type(error) for error in given_up} == {ProviderUnavailableError}

    provider.is_silent = False
    await network.check_testnet()
    await network.close()


async def requests_for_a_read(
    provider: ScriptedProvider, network: SolanaNetwork, cursor: str, paid: PaidFrom | None = None
) -> tuple[Counter[str], str]:
    provider.asked.clear()
    reading = await network.find_deposits(paid or unpaid(DEPOSIT_ADDRESS, SENDER, PAYOUT_SOL), cursor)
    found, cursor = reading.deposits, reading.cursor
    assert found == []

    return provider.asked.copy(), cursor


async def test_watching_costs_nothing_without_addresses_and_one_request_for_all_of_them(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["getMultipleAccounts"] = watched(SLOT)
    cursor = (await network.find_deposits(unpaid(), None)).cursor
    provider.asked.clear()
    assert await network.find_deposits(unpaid(), cursor) == Reading([], cursor, is_complete=True)
    assert provider.asked == Counter()

    provider.answers["getMultipleAccounts"] = watched(SLOT, 0, 0, 0)
    asked, cursor = await requests_for_a_read(provider, network, cursor)
    assert asked == Counter({"getMultipleAccounts": 1})


async def test_an_address_with_money_is_read_while_a_payment_from_it_is_on_its_way_and_once_an_hour(
    provider: ScriptedProvider, network: SolanaNetwork
) -> None:
    cursor = one_of_three_has_money()
    paid = PaidFrom(unpaid(DEPOSIT_ADDRESS, SENDER, PAYOUT_SOL))

    async def is_read_at(slot: int) -> bool:
        nonlocal cursor
        provider.answers["getMultipleAccounts"] = watched(slot, 5, 0, 0)
        asked, cursor = await requests_for_a_read(provider, network, cursor, paid)
        assert asked["getMultipleAccounts"] == 1

        return asked["getSignaturesForAddress"] == 1

    assert not await is_read_at(SLOT + 1)

    paid[DEPOSIT_ADDRESS] = [REFUND.tx_hash]
    assert await is_read_at(SLOT + 2)
    assert await is_read_at(SLOT + 3)

    provider.answers |= {"getSignaturesForAddress": [row(REFUND.tx_hash, SLOT + 5)], "getTransaction": arrival(0, balance=5)}
    assert await is_read_at(SLOT + 6)
    assert not await is_read_at(SLOT + 7)
    assert not await is_read_at(SLOT + 5 + SOLANA.full_read_slots)
    assert await is_read_at(SLOT + 6 + SOLANA.full_read_slots)


def two_arrivals(signature: str, _: object) -> object:
    return arrival(10, balance=10) if signature == SIGNATURE else arrival(20, balance=30)


async def test_a_history_that_does_not_explain_the_balance_is_read_again(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    start = (await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)).cursor
    provider.answers |= {"getMultipleAccounts": watched(SLOT + 5, 30), "getSignaturesForAddress": []}
    reading = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), start)
    found, cursor = reading.deposits, reading.cursor
    assert (found, reached(cursor)) == ([], {DEPOSIT_ADDRESS: (0, SLOT)})

    provider.answers |= {"getSignaturesForAddress": [row(SIGNATURE, SLOT + 1)], "getTransaction": arrival(10, balance=10)}
    reading = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), cursor)
    found, cursor = reading.deposits, reading.cursor
    assert (found, reached(cursor)) == ([Deposit(DEPOSIT_ADDRESS, SIGNATURE, Decimal("1E-8"))], {DEPOSIT_ADDRESS: (0, SLOT)})

    provider.answers |= {
        "getSignaturesForAddress": [row(OTHER_SIGNATURE, SLOT + 4), row(SIGNATURE, SLOT + 1)],
        "getTransaction": two_arrivals,
    }
    reading = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), cursor)
    found, cursor = reading.deposits, reading.cursor
    assert [(deposit.tx_hash, deposit.amount) for deposit in found] == [(SIGNATURE, Decimal("1E-8")), (OTHER_SIGNATURE, Decimal("2E-8"))]
    assert reached(cursor) == {DEPOSIT_ADDRESS: (30, SLOT + 5)}


async def test_a_transaction_without_its_content_is_waited_for(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 30),
        "getSignaturesForAddress": [row(SIGNATURE, SLOT - 1)],
        "getTransaction": None,
    }

    waiting = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)
    assert (waiting.deposits, waiting.is_complete) == ([], False)

    provider.answers["getTransaction"] = arrival(30, balance=30)
    reading = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), waiting.cursor)
    assert ([deposit.tx_hash for deposit in reading.deposits], reading.is_complete) == ([SIGNATURE], True)


async def test_one_unreadable_history_does_not_hold_back_the_deposits_of_the_others(provider: ScriptedProvider) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 5, 10),
        "getSignaturesForAddress": in_turn(Failure(-32000, "Request timed out."), [row(SIGNATURE, SLOT - 1)]),
        "getTransaction": arrival(10, balance=10, address=SENDER),
    }
    reading = await reader(provider, histories_at_once=1).read(unpaid(DEPOSIT_ADDRESS, SENDER), None)

    assert ([deposit.address for deposit in reading.deposits], reading.is_complete) == ([SENDER], False)
    assert reached(reading.cursor) == {DEPOSIT_ADDRESS: (-1, 0), SENDER: (10, SLOT)}


async def test_a_read_tells_what_broke_on_one_address_and_goes_on_with_the_others(
    provider: ScriptedProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    bug = RuntimeError("a bug")
    read_of_any_address = AddressReader.read

    async def read_or_break(address_reader: AddressReader) -> None:
        if address_reader.address == DEPOSIT_ADDRESS:
            raise bug

        await read_of_any_address(address_reader)

    monkeypatch.setattr(AddressReader, "read", read_or_break)
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 5, 10),
        "getSignaturesForAddress": [row(SIGNATURE, SLOT - 1)],
        "getTransaction": arrival(10, balance=10, address=SENDER),
    }
    reading = await reader(provider).read(unpaid(DEPOSIT_ADDRESS, SENDER), None)

    assert ([deposit.address for deposit in reading.deposits], reading.is_complete, reading.failures) == ([SENDER], False, (bug,))


async def test_a_read_is_complete_when_every_balance_is_explained(provider: ScriptedProvider) -> None:
    deposits = reader(provider)
    provider.answers |= {"getMultipleAccounts": watched(SLOT, 0, 10), "getSignaturesForAddress": [row(SIGNATURE, SLOT - 1)]}
    provider.answers["getTransaction"] = arrival(9, balance=9, address=SENDER)
    reading = await deposits.read(unpaid(DEPOSIT_ADDRESS, SENDER), None)
    assert not reading.is_complete

    provider.answers["getTransaction"] = arrival(10, balance=10, address=SENDER)
    reading = await deposits.read(unpaid(DEPOSIT_ADDRESS, SENDER), reading.cursor)
    assert reading.is_complete

    provider.answers["getMultipleAccounts"] = watched(SLOT + 1, 0, 10)
    assert (await deposits.read(unpaid(DEPOSIT_ADDRESS, SENDER), reading.cursor)).is_complete
    assert (await deposits.read(unpaid(), reading.cursor)) == Reading([], SavedProgress(SLOT).cursor, is_complete=True)


@pytest.mark.parametrize(
    ("age_seconds", "is_complete"), [(0, True), (SOLANA.newest_slot_seconds - 20, True), (SOLANA.newest_slot_seconds + 20, False)]
)
async def test_a_node_that_stands_still_gives_its_deposits_but_no_complete_read(
    provider: ScriptedProvider, network: SolanaNetwork, age_seconds: float, *, is_complete: bool
) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 10, age_seconds=age_seconds),
        "getSignaturesForAddress": [row(SIGNATURE, SLOT - 1)],
        "getTransaction": arrival(10, balance=10),
    }
    first = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)
    assert ([deposit.tx_hash for deposit in first.deposits], first.is_complete, first.is_current) == ([SIGNATURE], is_complete, is_complete)

    provider.asked.clear()
    assert (await network.find_deposits(unpaid(DEPOSIT_ADDRESS), first.cursor)).is_complete == is_complete
    assert provider.asked == Counter({"getMultipleAccounts": 1})


async def test_without_addresses_the_provider_is_asked_once_a_minute_whether_it_works(provider: ScriptedProvider) -> None:
    provider.answers["getMultipleAccounts"] = watched(SLOT)
    deposits = reader(provider, idle_seconds=0.2)
    cursor = (await deposits.read(unpaid(), None)).cursor
    assert (await deposits.read(unpaid(), cursor)).is_current is None

    await asyncio.sleep(0.25)
    provider.asked.clear()
    assert (await deposits.read(unpaid(), cursor)).is_current is True
    assert provider.asked == Counter({"getMultipleAccounts": 1})


@pytest.mark.parametrize("answer", [Failure(429, "slow down"), watched(SLOT, age_seconds=SOLANA.newest_slot_seconds + 20)], ids=["silent", "still"])
async def test_without_addresses_a_provider_that_does_not_work_is_asked_in_every_read(provider: ScriptedProvider, answer: object) -> None:
    provider.answers["getMultipleAccounts"] = answer
    deposits = reader(provider)
    cursor = SavedProgress(SLOT).cursor

    for _ in range(2):
        with contextlib.suppress(ProviderUnavailableError):
            assert (await deposits.read(unpaid(), cursor)).is_current is False

    assert provider.asked["getMultipleAccounts"] == 2

    provider.answers["getMultipleAccounts"] = watched(SLOT)
    reading = await deposits.read(unpaid(), cursor)
    assert (reading.cursor, reading.is_complete, reading.is_current) == (cursor, True, True)


@pytest.mark.parametrize("told", [None, account(1), account(1, b"1234")], ids=["none", "empty", "short"])
async def test_a_read_without_a_readable_clock_is_no_answer(provider: ScriptedProvider, network: SolanaNetwork, told: object) -> None:
    provider.answers["getMultipleAccounts"] = at(SLOT, [told, None])

    with pytest.raises(ProviderUnavailableError):
        await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)


async def test_more_addresses_than_fit_in_one_question_are_all_read(provider: ScriptedProvider) -> None:
    def all_empty(asked: list[str], _: object) -> object:
        return watched(SLOT, *[0] * (len(asked) - 1))

    addresses = [SolanaKeys("DEPOSIT_SEED", DEPOSIT_SEED).address(index) for index in range(5)]
    provider.answers["getMultipleAccounts"] = all_empty
    reading = await reader(provider, accounts_at_once=3).read(unpaid(*addresses), None)

    assert provider.asked["getMultipleAccounts"] == 3
    assert all(len(cast("list[str]", question[0])) <= 3 for method, question in provider.questions if method == "getMultipleAccounts")
    assert set(reached(reading.cursor)) == set(addresses)


async def test_balances_from_before_the_last_read_are_not_believed(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["getMultipleAccounts"] = in_turn(watched(SLOT + 1, 0), watched(SLOT, 0))
    cursor = (await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)).cursor

    with pytest.raises(ProviderUnavailableError, match="behind"):
        await network.find_deposits(unpaid(DEPOSIT_ADDRESS), cursor)


async def test_a_failed_transfer_is_told_by_the_history_without_reading_it(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 10),
        "getSignaturesForAddress": [row(SIGNATURE, SLOT - 1), row(OTHER_SIGNATURE, SLOT - 2, {"InstructionError": [2, {"Custom": 1}]})],
        "getTransaction": arrival(10, balance=10),
    }
    reading = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)

    assert [deposit.tx_hash for deposit in reading.deposits] == [SIGNATURE]
    assert provider.asked["getTransaction"] == 1


async def test_a_first_read_without_addresses_remembers_where_to_start(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {"getSlot": SOLANA.first_read_slots + SLOT, "getMultipleAccounts": watched(SOLANA.first_read_slots + SLOT)}
    cursor = (await network.find_deposits(unpaid(), None)).cursor

    assert json.loads(cursor) == {"slot": SLOT, "addresses": {}}


async def test_a_transfer_from_after_the_balance_was_read_is_left_for_the_next_read(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 10),
        "getSignaturesForAddress": [row(OTHER_SIGNATURE, SLOT + 1), row(SIGNATURE, SLOT - 1)],
        "getTransaction": arrival(10, balance=10),
    }
    reading = await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)

    assert ([deposit.tx_hash for deposit in reading.deposits], reading.is_complete) == ([SIGNATURE], True)


async def test_no_older_page_is_asked_for_once_the_known_slot_is_reached(provider: ScriptedProvider) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 30),
        "getSignaturesForAddress": in_turn([row(OTHER_SIGNATURE, SLOT - 1), row(SIGNATURE, SLOT - 5)], []),
        "getTransaction": arrival(20, balance=30),
    }
    reading = await reader(provider, signatures_at_once=2).read(unpaid(DEPOSIT_ADDRESS), saved(SLOT - 5, **{DEPOSIT_ADDRESS: (10, SLOT - 5)}))

    assert [deposit.tx_hash for deposit in reading.deposits] == [OTHER_SIGNATURE]
    assert provider.asked["getSignaturesForAddress"] == 1


@pytest.mark.parametrize(
    "content",
    [
        arrival(10, balance=10, instruction=("other", "transfer")),
        arrival(10, balance=10, instruction=("system", "transferWithSeed")),
        arrival(10, balance=10, err={"InstructionError": [2, {"Custom": 1}]}),
    ],
    ids=["another program", "another instruction", "failed"],
)
async def test_only_a_plain_transfer_that_went_through_is_a_deposit(
    provider: ScriptedProvider, network: SolanaNetwork, content: dict[str, object]
) -> None:
    provider.answers |= {
        "getMultipleAccounts": watched(SLOT, 10),
        "getSignaturesForAddress": [row(SIGNATURE, SLOT - 1)],
        "getTransaction": content,
    }

    assert (await network.find_deposits(unpaid(DEPOSIT_ADDRESS), None)).deposits == []


@pytest.mark.parametrize(("from_index", "level"), [(None, "finalized"), (0, "finalized"), (1, "confirmed")])
async def test_a_refund_counts_what_arrived_a_moment_ago_and_a_payout_and_an_example_deposit_only_what_is_final(
    provider: ScriptedProvider, network: SolanaNetwork, from_index: int | None, level: str
) -> None:
    await network.sign(Transfer(from_index, PAYOUT_SOL, AMOUNT))

    assert [settings_of(provider, method)[0]["commitment"] for method in ("getBalance", "simulateTransaction")] == [level, level]


async def test_a_refund_never_counts_on_a_balance_from_before_its_blockhash(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["getBalance"] = at(SLOT - 1, 10_000_000)

    with pytest.raises(ProviderUnavailableError, match="getBalance was answered at slot 999, before slot 1000"):
        await network.sign(Transfer(1, PAYOUT_SOL, AMOUNT))


async def test_a_long_search_for_an_expired_transaction_goes_on_where_it_stopped(provider: ScriptedProvider) -> None:
    config = config_on(provider)
    network = solana_network(replace(config, solana=replace(config.solana, signatures_at_once=1)))
    pages = {None: row(OTHER_SIGNATURE, 950), OTHER_SIGNATURE: Failure(-32000, "Request timed out."), "older": row("oldest", 400)}

    def page(_: str, question: dict[str, str]) -> object:
        found = pages[question.get("before")]

        return found if isinstance(found, Failure) else [found]

    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), "getSignaturesForAddress": page}

    with pytest.raises(ProviderUnavailableError, match="timed out"):
        await network.tx_state(TX)

    pages[OTHER_SIGNATURE] = row("older", 900)
    provider.asked.clear()
    assert await network.tx_state(TX) == TxState(TxKind.DEAD)
    assert provider.asked["getSignaturesForAddress"] == 2

    pages[OTHER_SIGNATURE] = row(SIGNATURE, 900)
    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)
    await network.close()


async def test_a_new_address_is_read_since_the_oldest_of_the_answers_about_the_others(provider: ScriptedProvider) -> None:
    addresses = [SolanaKeys("DEPOSIT_SEED", DEPOSIT_SEED).address(index) for index in range(2, 5)]
    deposits = reader(provider, accounts_at_once=3)
    provider.answers["getMultipleAccounts"] = in_turn(watched(SLOT, 0, 0), watched(SLOT + 9, 0))
    first = await deposits.read(unpaid(*addresses), None)

    provider.answers |= {
        "getMultipleAccounts": in_turn(watched(SLOT + 9, 10, 0), watched(SLOT + 9, 0, 0)),
        "getSignaturesForAddress": [row(SIGNATURE, SLOT + 1)],
        "getTransaction": arrival(10, balance=10),
    }
    second = await deposits.read(unpaid(DEPOSIT_ADDRESS, *addresses), first.cursor)

    assert [deposit.tx_hash for deposit in second.deposits] == [SIGNATURE]


async def test_one_old_answer_about_some_of_the_addresses_makes_a_read_incomplete(provider: ScriptedProvider) -> None:
    addresses = [SolanaKeys("DEPOSIT_SEED", DEPOSIT_SEED).address(index) for index in range(4)]
    old = watched(SLOT, 0, 0, age_seconds=SOLANA.newest_slot_seconds + 20)

    for answers in ((old, watched(SLOT, 0, 0)), (watched(SLOT, 0, 0), old)):
        provider.answers["getMultipleAccounts"] = in_turn(*answers)
        reading = await reader(provider, accounts_at_once=3).read(unpaid(*addresses), None)
        assert not reading.is_complete
