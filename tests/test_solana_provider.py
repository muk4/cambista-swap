import asyncio
import json
import logging
import traceback
from base64 import b64decode
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from scripted_provider import API_KEY, DEVNET_GENESIS_HASH, Failure, ScriptedProvider, scripted_provider
from solders.transaction import Transaction
from swapping import PAYOUT_SOL
from test_ethereum_provider import OUTAGES, WORDS

from cambista.chains.base import (
    AmountBelowFeeError,
    Deposit,
    ProviderUnavailableError,
    RejectedError,
    SignedTx,
    Transfer,
    TxKind,
    TxState,
    WrongNetworkError,
)
from cambista.chains.sol.keys import SolanaKeys
from cambista.config import SOLANA, Config
from cambista.main import solana_network

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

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
BLOCKHASH = {"blockhash": DEVNET_GENESIS_HASH, "lastValidBlockHeight": LAST_HEIGHT}
MAINNET_GENESIS_HASH = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
CALLS: dict[str, Callable[[SolanaNetwork], Awaitable[object]]] = {
    "check_testnet": lambda network: network.check_testnet(),
    "balance": lambda network: network.balance(SENDER),
    "find_deposits": lambda network: network.find_deposits([DEPOSIT_ADDRESS], None),
    "deposit_state": lambda network: network.deposit_state(Deposit(DEPOSIT_ADDRESS, SIGNATURE, AMOUNT)),
    "sign": lambda network: network.sign(Transfer(None, PAYOUT_SOL, AMOUNT)),
    "broadcast": lambda network: network.broadcast(TX),
    "tx_state": lambda network: network.tx_state(TX),
}
REFUSING_PROBLEMS = [
    "InsufficientFundsForFee",
    "AccountNotFound",
    {"InsufficientFundsForRent": {"account_index": 1}},
    {"InstructionError": [2, {"Custom": 1}]},
    {"InstructionError": [2, "ReadonlyLamportChange"]},
]
NODE_PROBLEMS = ["BlockhashNotFound", "AccountInUse", "ClusterMaintenance", "SomethingNew", {"SomethingNew": 1}]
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


def refused(problem: object) -> Failure:
    return Failure(-32002, "Transaction simulation failed", {"err": problem, "logs": []})


def network_on(provider: ScriptedProvider, seconds: float = 0.3) -> SolanaNetwork:
    config = Config(database_url="", alchemy_api_key=API_KEY, payout_seed=PAYOUT_SEED, deposit_seed=DEPOSIT_SEED)

    return solana_network(replace(config, solana=replace(config.solana, provider_url=provider.url, call_seconds=seconds)))


def settings_of(provider: ScriptedProvider, method: str) -> list[Any]:
    return [question[-1] for asked, question in provider.questions if asked == method]


@pytest.fixture
async def provider() -> AsyncIterator[ScriptedProvider]:
    async with scripted_provider() as provider:
        provider.answers |= {
            "getSlot": SLOT,
            "getEpochInfo": epoch(LAST_HEIGHT),
            "getBalance": at(SLOT, 1_000_000_000),
            "getMultipleAccounts": at(SLOT, [None]),
            "getSignatureStatuses": at(SLOT, [None]),
            "getSignaturesForAddress": [],
            "getLatestBlockhash": at(SLOT, BLOCKHASH),
            "getFeeForMessage": at(SLOT, 5000),
            "getRecentPrioritizationFees": [],
            "getMinimumBalanceForRentExemption": 890_880,
            "simulateTransaction": at(SLOT, {"err": None, "logs": []}),
            "sendTransaction": SIGNATURE,
        }

        yield provider


@pytest.fixture
async def network(provider: ScriptedProvider) -> AsyncIterator[SolanaNetwork]:
    network = network_on(provider)

    yield network

    await network.close()


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("outage", OUTAGES)
async def test_an_outage_is_no_refusal_and_shows_no_secret(
    provider: ScriptedProvider, network: SolanaNetwork, outage: str, call: str, caplog: pytest.LogCaptureFixture
) -> None:
    OUTAGES[outage](provider)

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderUnavailableError) as caught:
        await CALLS[call](network)

    with caplog.at_level(logging.DEBUG):
        await network.close()

    told = "".join([*traceback.format_exception(caught.value), caplog.text])
    assert API_KEY not in told
    assert not WORDS & set(told.split())


async def test_a_provider_that_is_not_there_is_unavailable_and_its_address_is_not_shown(provider: ScriptedProvider) -> None:
    provider.url = "http://127.0.0.1:9/v2"
    network = network_on(provider, seconds=5)

    with pytest.raises(ProviderUnavailableError) as caught:
        await network.check_testnet()

    assert API_KEY not in "".join(traceback.format_exception(caught.value))
    await network.close()


async def test_a_key_repeated_by_the_provider_is_not_passed_on(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["sendTransaction"] = Failure(-32000, f"no access for {API_KEY}")

    with pytest.raises(ProviderUnavailableError, match="no access") as caught:
        await network.broadcast(TX)

    assert API_KEY not in str(caught.value)


@pytest.mark.parametrize("problem", REFUSING_PROBLEMS, ids=str)
async def test_a_transfer_that_the_network_would_not_execute_is_refused(provider: ScriptedProvider, network: SolanaNetwork, problem: object) -> None:
    provider.answers |= {"sendTransaction": refused(problem), "simulateTransaction": at(SLOT, {"err": problem})}

    for call in ("broadcast", "sign"):
        with pytest.raises(RejectedError):
            await CALLS[call](network)


@pytest.mark.parametrize("problem", NODE_PROBLEMS, ids=str)
async def test_a_simulation_that_says_nothing_about_the_transfer_is_no_refusal(
    provider: ScriptedProvider, network: SolanaNetwork, problem: object
) -> None:
    provider.answers |= {"sendTransaction": refused(problem), "simulateTransaction": at(SLOT, {"err": problem})}

    for call in ("broadcast", "sign"):
        with pytest.raises(ProviderUnavailableError):
            await CALLS[call](network)


@pytest.mark.parametrize("answer", NOT_AN_ANSWER, ids=str)
async def test_trouble_of_the_node_while_sending_or_checking_is_no_refusal(
    provider: ScriptedProvider, network: SolanaNetwork, answer: object
) -> None:
    provider.answers |= {"sendTransaction": answer, "simulateTransaction": answer}

    for call in ("broadcast", "sign"):
        with pytest.raises(ProviderUnavailableError):
            await CALLS[call](network)


async def test_a_transaction_the_network_already_has_is_no_refusal(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.answers["sendTransaction"] = refused("AlreadyProcessed")

    await network.broadcast(TX)


async def test_a_lost_answer_to_a_sent_transaction_does_not_say_that_nothing_was_sent(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.delay_seconds = 1

    with pytest.raises(ProviderUnavailableError, match=r"^The provider did not answer in 0\.3 seconds$"):
        await network.broadcast(TX)

    provider.delay_seconds = 0
    provider.answers["getSignatureStatuses"] = status()
    assert await network.tx_state(TX) == TxState(TxKind.CONFIRMED, 1)


async def test_a_transaction_is_sent_only_through_a_node_that_knows_the_slot_it_was_signed_at(
    provider: ScriptedProvider, network: SolanaNetwork
) -> None:
    await network.broadcast(TX)

    assert settings_of(provider, "sendTransaction") == [{"encoding": "base64", "preflightCommitment": "finalized", "minContextSlot": 500}]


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
    statuses = iter([at(SLOT, [None]), status()])
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), "getSignatureStatuses": lambda: next(statuses)}

    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)


async def test_a_second_look_at_a_node_that_is_behind_says_nothing(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    statuses = iter([at(SLOT, [None]), at(SLOT - 1, [None])])
    provider.answers |= {"getEpochInfo": epoch(DEAD_HEIGHT), "getSignatureStatuses": lambda: next(statuses)}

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


async def test_a_refund_never_goes_to_zero_and_never_takes_more_than_the_address_holds(network: SolanaNetwork) -> None:
    for amount in ("0.0000125", "0.000000001"):
        with pytest.raises(AmountBelowFeeError):
            await network.sign(Transfer(1, PAYOUT_SOL, Decimal(amount)))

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


async def test_calls_that_were_given_up_do_not_stop_the_later_ones(provider: ScriptedProvider) -> None:
    network = network_on(provider, seconds=2)

    for steps in range(60):
        calls = [asyncio.create_task(network.check_testnet()) for _ in range(30)]

        for _ in range(steps % 30):
            await asyncio.sleep(0)

        for call in calls:
            call.cancel()

        await asyncio.gather(*calls, return_exceptions=True)

    await asyncio.gather(*(network.check_testnet() for _ in range(30)))
    await network.close()


async def test_calls_that_ran_out_of_time_do_not_stop_the_later_ones(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    provider.delay_seconds = 1
    given_up = await asyncio.gather(*(network.check_testnet() for _ in range(200)), return_exceptions=True)
    assert {type(error) for error in given_up} == {ProviderUnavailableError}

    provider.delay_seconds = 0
    await network.check_testnet()


def test_a_seed_that_is_no_seed_is_named_and_not_shown() -> None:
    with pytest.raises(ValueError, match="DEPOSIT_SEED") as caught:
        SolanaKeys("DEPOSIT_SEED", " ".join(DEPOSIT_SEED.split()[-3:]))

    assert not WORDS & set("".join(traceback.format_exception(caught.value)).replace("'", " ").split())


def test_a_call_gives_up_before_the_loop_does() -> None:
    assert SOLANA.call_seconds < Config(database_url="").network_timeout_seconds


async def test_watching_costs_one_request_and_an_address_with_money_one_more_each_minute(provider: ScriptedProvider, network: SolanaNetwork) -> None:
    _, cursor = await network.find_deposits([], None)
    provider.asked.clear()
    assert await network.find_deposits([], cursor) == ([], cursor)
    assert provider.asked == Counter()

    addresses = [DEPOSIT_ADDRESS, SENDER, PAYOUT_SOL]
    provider.answers["getMultipleAccounts"] = at(SLOT, [None] * 3)
    _, cursor = await network.find_deposits(addresses, cursor)
    assert provider.asked == Counter({"getMultipleAccounts": 1})

    cursor = json.dumps({"slot": SLOT, "accounts": {DEPOSIT_ADDRESS: [5, SLOT], SENDER: [0, SLOT], PAYOUT_SOL: [0, SLOT]}})

    for slot, histories in ((SLOT + SOLANA.full_read_slots - 1, 0), (SLOT + SOLANA.full_read_slots, 1)):
        provider.answers["getMultipleAccounts"] = at(slot, [{"lamports": 5}, None, None])
        provider.asked.clear()
        await network.find_deposits(addresses, cursor)
        assert provider.asked == Counter({"getMultipleAccounts": 1, "getSignaturesForAddress": histories})
