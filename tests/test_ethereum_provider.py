import asyncio
import logging
import time
import traceback
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED, SOMEBODY
from scripted_provider import API_KEY, SILENCE, Failure, ScriptedProvider, scripted_provider

from cambista.chains.base import Deposit, ProviderUnavailableError, RejectedError, SignedTx, Transfer, TxKind, TxState, WrongNetworkError
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.saved_data import OtherNetworkDataError
from cambista.config import Config
from cambista.main import ethereum_network

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from cambista.chains.eth.network import EthereumNetwork

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
PLENTY_SECONDS = 30
ONCE = {"eth_getBlockReceipts": 1}
SLOT_SECONDS = 12
NEWEST_BLOCK_SECONDS = Config.ethereum.newest_block_seconds
UNLISTED = Failure(-32000, "the gas pump is empty")
NEW_ADDRESS = "0x52908400098527886E0F7030069857D2E4169EE7"
TX = SignedTx("0x" + "12" * 32, b"\x02", {"from": SOMEBODY, "nonce": "0"}, AMOUNT)
PAID = {"hash": "0x7", "from": NEW_ADDRESS, "to": SOMEBODY.lower(), "nonce": "0x0", "value": "0x5"}
WORDS = {*PAYOUT_SEED.split(), *DEPOSIT_SEED.split()}
CALLS: dict[str, Callable[[EthereumNetwork], Awaitable[object]]] = {
    "check_testnet": lambda network: network.check_testnet(),
    "balance": lambda network: network.balance(SOMEBODY),
    "find_deposits": lambda network: network.find_deposits([SOMEBODY], None),
    "deposit_state": lambda network: network.deposit_state(Deposit(SOMEBODY, TX.tx_hash, AMOUNT)),
    "sign": lambda network: network.sign(Transfer(None, SOMEBODY, AMOUNT)),
    "broadcast": lambda network: network.broadcast(TX),
    "tx_state": lambda network: network.tx_state(TX),
}
OUTAGES: dict[str, Callable[[ScriptedProvider], None]] = {
    "too many requests": lambda provider: vars(provider).update(status=429, raw_answer="{}"),
    "server error": lambda provider: vars(provider).update(status=500, raw_answer="{}"),
    "bad gateway": lambda provider: vars(provider).update(status=502, raw_answer="<html>"),
    "wrong key": lambda provider: vars(provider).update(status=401, raw_answer="{}"),
    "limit in the answer": lambda provider: vars(provider).update(answers=dict.fromkeys(provider.answers, Failure(429, "slow down"))),
    "internal error": lambda provider: vars(provider).update(answers=dict.fromkeys(provider.answers, Failure(-32603, "oops"))),
    "unable to answer": lambda provider: vars(provider).update(
        answers=dict.fromkeys(provider.answers, Failure(-32000, "Unable to complete request at this time."))
    ),
    "timed out inside": lambda provider: vars(provider).update(
        answers=dict.fromkeys(provider.answers, Failure(-32099, "Request timed out. Client should retry."))
    ),
    "bad request": lambda provider: vars(provider).update(status=400, raw_answer="{}"),
    "null": lambda provider: vars(provider).update(raw_answer="null"),
    "a list": lambda provider: vars(provider).update(raw_answer="[]"),
    "nothing": lambda provider: vars(provider).update(raw_answer="{}"),
    "an empty error": lambda provider: vars(provider).update(raw_answer='{"error": {}}'),
    "an error without a code": lambda provider: vars(provider).update(raw_answer='{"error": {"message": "oops"}}'),
    "an error of text": lambda provider: vars(provider).update(raw_answer='{"error": "execution reverted"}'),
    "no json": lambda provider: vars(provider).update(raw_answer="<html>"),
    "no answer in time": lambda provider: vars(provider).update(is_silent=True),
}


def network_on(provider: ScriptedProvider, seconds: float = PLENTY_SECONDS, estimate_seconds: float = PLENTY_SECONDS) -> EthereumNetwork:
    config = Config(database_url="", alchemy_api_key=API_KEY, payout_seed=PAYOUT_SEED, deposit_seed=DEPOSIT_SEED)
    limits = replace(config.ethereum, provider_url=provider.url, call_seconds=seconds, estimate_seconds=estimate_seconds)

    return ethereum_network(replace(config, ethereum=limits))


def block(age_seconds: float = 0) -> dict[str, object]:
    return {"hash": "0x1", "parentHash": "0x1", "timestamp": hex(int(time.time() - age_seconds)), "transactions": []}


def receipt_of(tx_hash: str, status: str = "0x1") -> dict[str, str]:
    return {"transactionHash": tx_hash, "blockNumber": "0x64", "blockHash": "0x1", "status": status}


def pay_in_newest_block(provider: ScriptedProvider, transfers: int) -> list[str]:
    paid = [hex(0xA0 + index) for index in range(transfers)]

    def receipts(block_hash: str) -> object:
        return [receipt_of("0x99"), *map(receipt_of, paid)] if block_hash == "0x1" else None

    provider.answers |= {
        "eth_getBlockByNumber": {**block(), "transactions": [{**PAID, "to": None, "hash": "0x99"}, *({**PAID, "hash": one} for one in paid)]},
        "eth_getTransactionReceipt": receipt_of,
        "eth_getBlockReceipts": receipts,
    }

    return paid


def estimate_for(receiver: str, *answers: object, others: object = "0x5208") -> Callable[[dict[str, str]], object]:
    waiting = [*answers]

    return lambda call: waiting.pop(0) if call["to"] == receiver else others


@pytest.fixture
async def provider() -> AsyncIterator[ScriptedProvider]:
    async with scripted_provider() as provider:
        provider.answers |= {
            "eth_blockNumber": "0x64",
            "eth_getBalance": "0xde0b6b3a7640000",
            "eth_getTransactionCount": "0x0",
            "eth_gasPrice": "0x3b9aca00",
            "eth_estimateGas": "0x5208",
            "eth_getTransactionReceipt": None,
            "eth_getTransactionByHash": None,
            "eth_getBlockByNumber": block(),
            "eth_sendRawTransaction": TX.tx_hash,
        }

        yield provider


@pytest.fixture
async def network(provider: ScriptedProvider) -> AsyncIterator[EthereumNetwork]:
    network = network_on(provider)

    yield network

    await network.close()


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("outage", OUTAGES)
async def test_an_outage_is_told_apart_from_a_refusal_and_shows_no_secret(
    provider: ScriptedProvider, network: EthereumNetwork, outage: str, call: str, caplog: pytest.LogCaptureFixture
) -> None:
    OUTAGES[outage](provider)
    network = network_on(provider, seconds=0.3) if provider.is_silent else network

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderUnavailableError) as caught:
        await CALLS[call](network)

    with caplog.at_level(logging.DEBUG):
        await network.close()

    told = "".join([*traceback.format_exception(caught.value), caplog.text])
    assert API_KEY not in told
    assert not WORDS & set(told.split())


@pytest.mark.parametrize("answer", ["0x", "0xzz", 5, [], {}, {"hash": 5}], ids=repr)
@pytest.mark.parametrize("call", CALLS)
async def test_an_unreadable_answer_is_no_answer(provider: ScriptedProvider, network: EthereumNetwork, call: str, answer: object) -> None:
    provider.answers = dict.fromkeys(provider.answers, answer)

    with pytest.raises(ProviderUnavailableError):
        await CALLS[call](network)


async def test_a_transaction_without_an_answer_is_not_taken_as_sent(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_sendRawTransaction"] = None

    with pytest.raises(ProviderUnavailableError):
        await network.broadcast(TX)


@pytest.mark.parametrize("missing", ["from", "hash", "nonce", "value"])
async def test_a_block_with_an_unreadable_transaction_is_not_read(provider: ScriptedProvider, network: EthereumNetwork, missing: str) -> None:
    transaction = {name: value for name, value in PAID.items() if name != missing}
    provider.answers["eth_getBlockByNumber"] = {"hash": "0x1", "parentHash": "0x1", "timestamp": "0x1", "transactions": [transaction]}

    with pytest.raises(ProviderUnavailableError):
        await network.find_deposits([SOMEBODY], "99:")


@pytest.mark.parametrize(
    ("failure", "is_refused"),
    [
        (Failure(3, "execution reverted"), True),
        (Failure(-32000, "execution reverted: not today"), True),
        (Failure(-32000, "insufficient funds for transfer"), True),
        (Failure(-32000, "gas required exceeds allowance (200000000)"), True),
        (Failure(-32000, "invalid opcode: INVALID"), True),
        (Failure(-32000, "stack limit reached 1024 (1023)"), True),
        (Failure(-32000, "gas uint64 overflow"), True),
        (Failure(-32000, "return data out of bounds"), True),
        (Failure(-32000, "out of memory"), True),
        (Failure(-32003, "EVM error InvalidFEOpcode"), True),
        (Failure(-32003, "Out of gas: gas required exceeds allowance: 30000000"), True),
        (Failure(-32000, "header not found"), False),
        (Failure(-32602, "invalid params"), False),
        (Failure(-32001, "Unable to complete request at this time."), False),
    ],
    ids=str,
)
async def test_only_a_known_refusal_of_the_estimate_is_a_refusal(
    provider: ScriptedProvider, network: EthereumNetwork, failure: Failure, *, is_refused: bool
) -> None:
    provider.answers["eth_estimateGas"] = failure

    with pytest.raises(RejectedError if is_refused else ProviderUnavailableError):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT))


async def test_a_provider_that_is_not_there_is_unavailable(provider: ScriptedProvider) -> None:
    provider.url = "http://127.0.0.1:9/v2"
    network = network_on(provider)

    with pytest.raises(ProviderUnavailableError) as caught:
        await network.check_testnet()

    assert API_KEY not in "".join(traceback.format_exception(caught.value))
    await network.close()


async def test_a_key_repeated_by_the_provider_is_not_passed_on(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_sendRawTransaction"] = Failure(-32000, f"insufficient funds, said {API_KEY}")

    with pytest.raises(RejectedError, match="insufficient funds") as caught:
        await network.broadcast(TX)

    assert API_KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("said", "is_refused"),
    [
        ("already known", False),
        ("AlreadyKnown", False),
        ("nonce too low: next nonce 5, tx nonce 4", False),
        ("insufficient funds for gas * price + value", True),
        ("replacement transaction underpriced", True),
        ("intrinsic gas too low: gas 21000, minimum needed 204600", True),
    ],
)
async def test_an_answer_that_can_mean_the_network_has_the_transaction_is_no_refusal(
    provider: ScriptedProvider, network: EthereumNetwork, said: str, *, is_refused: bool
) -> None:
    provider.answers["eth_sendRawTransaction"] = Failure(-32000, said)

    if is_refused:
        with pytest.raises(RejectedError):
            await network.broadcast(TX)
    else:
        await network.broadcast(TX)


async def test_a_missing_answer_is_never_taken_for_a_dead_transaction(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)

    provider.answers["eth_getTransactionCount"] = "0x5"
    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)


@pytest.mark.parametrize(("block_hash", "kind"), [("0x1", TxKind.DEAD), ("0x2", TxKind.UNKNOWN)])
async def test_a_nonce_used_in_a_block_that_later_blocks_are_not_built_on_proves_nothing(
    provider: ScriptedProvider, network: EthereumNetwork, block_hash: str, kind: TxKind
) -> None:
    other = {**PAID, "from": SOMEBODY.lower()}
    provider.answers["eth_getTransactionCount"] = "0x1"
    provider.answers["eth_getBlockByNumber"] = {"hash": block_hash, "parentHash": "0x1", "timestamp": "0x1", "transactions": [other]}

    assert await network.tx_state(TX) == TxState(kind)


async def test_a_deposit_whose_receipt_is_from_another_block_is_not_taken_yet(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    receipt = {**receipt_of("0x7"), "blockHash": "0x2"}
    provider.answers |= {
        "eth_getBlockByNumber": {"hash": "0x1", "parentHash": "0x1", "timestamp": "0x1", "transactions": [PAID]},
        "eth_getTransactionReceipt": receipt,
    }

    with pytest.raises(ProviderUnavailableError):
        await network.find_deposits([SOMEBODY], "99:")

    provider.answers["eth_getTransactionReceipt"] = {**receipt, "blockHash": "0x1"}
    found = (await network.find_deposits([SOMEBODY], "99:")).deposits
    assert found == [Deposit(SOMEBODY, "0x7", Decimal("5e-18"))]


@pytest.mark.parametrize(
    ("transfers", "asked"), [(0, {}), (1, {"eth_getTransactionReceipt": 1}), (3, {"eth_getTransactionReceipt": 3}), (4, ONCE), (900, ONCE)]
)
async def test_many_transfers_in_a_block_take_one_request(
    provider: ScriptedProvider, network: EthereumNetwork, transfers: int, asked: dict[str, int]
) -> None:
    paid = pay_in_newest_block(provider, transfers)
    reading = await network.find_deposits([SOMEBODY], "99:")

    assert [deposit.tx_hash for deposit in reading.deposits] == paid
    assert provider.asked == Counter({"eth_blockNumber": 1, "eth_getBlockByNumber": 1, **asked})


@pytest.mark.parametrize(
    "answer",
    [
        None,
        [],
        "0x1",
        Failure(-32601, "the method eth_getBlockReceipts does not exist"),
        Failure(3, "execution reverted"),
        [receipt_of("0xa0"), receipt_of("0xa1"), receipt_of("0xa2")],
        [receipt_of("0xa0"), receipt_of("0xa1"), receipt_of("0xa2"), {**receipt_of("0xa3"), "blockHash": "0x2"}],
        [receipt_of("0xa0"), receipt_of("0xa1"), receipt_of("0xa2"), {"transactionHash": "0xa3", "blockHash": "0x1"}],
        [receipt_of("0xa0"), receipt_of("0xa1"), receipt_of("0xa2"), receipt_of("0xa3"), None],
    ],
    ids=["null", "empty", "text", "no such method", "refusal", "one missing", "one of another block", "one without a status", "unreadable"],
)
async def test_a_block_without_good_receipts_waits_and_the_blocks_before_it_are_kept(
    provider: ScriptedProvider, network: EthereumNetwork, answer: object
) -> None:
    pay_in_newest_block(provider, 4)
    crowded = provider.answers["eth_getBlockByNumber"]
    provider.answers["eth_getBlockReceipts"] = answer

    with pytest.raises(ProviderUnavailableError, match="No block was read"):
        await network.find_deposits([SOMEBODY], "99:")

    def crowded_only_at_the_end(number: str, _with_transactions: object) -> object:
        return crowded if number == "0x64" else block()

    provider.answers["eth_getBlockByNumber"] = crowded_only_at_the_end
    reading = await network.find_deposits([SOMEBODY], "97:")
    assert (reading.deposits, reading.cursor.split(":")[0], reading.is_complete) == ([], "99", False)


async def test_a_failed_transfer_among_many_is_no_deposit(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    paid = pay_in_newest_block(provider, 5)
    provider.answers["eth_getBlockReceipts"] = [receipt_of(tx_hash, "0x0" if tx_hash == paid[2] else "0x1") for tx_hash in paid]
    reading = await network.find_deposits([SOMEBODY], "99:")

    assert [deposit.tx_hash for deposit in reading.deposits] == [*paid[:2], *paid[3:]]


async def test_what_the_in_memory_network_saved_is_named_as_such(network: EthereumNetwork) -> None:
    with pytest.raises(OtherNetworkDataError, match="empty database"):
        await network.find_deposits([SOMEBODY], "5f2c:7")

    with pytest.raises(OtherNetworkDataError, match="empty database"):
        await network.tx_state(replace(TX, chain_data={}))

    with pytest.raises(OtherNetworkDataError, match="empty database"):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT, after={}))


async def test_a_block_that_later_blocks_are_not_built_on_confirms_nothing(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_getTransactionReceipt"] = {**receipt_of(TX.tx_hash), "blockNumber": "0x1", "blockHash": "0x1"}
    assert (await network.tx_state(TX)).kind is TxKind.CONFIRMED

    provider.answers["eth_getTransactionReceipt"] = {**receipt_of(TX.tx_hash), "blockNumber": "0x1", "blockHash": "0x2"}
    assert await network.tx_state(TX) == TxState(TxKind.PENDING, 5)


async def test_another_chain_is_a_wrong_network(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    await network.check_testnet()
    provider.answers["eth_chainId"] = "0x1"

    with pytest.raises(WrongNetworkError, match="chain 1 instead of 11155111"):
        await network.check_testnet()


async def test_calls_that_were_given_up_do_not_stop_the_later_ones(provider: ScriptedProvider) -> None:
    network = network_on(provider)

    for steps in range(40):
        calls = [asyncio.create_task(network.check_testnet()) for _ in range(5)]

        for _ in range(steps % 8):
            await asyncio.sleep(0)

        for call in calls:
            call.cancel()

        await asyncio.gather(*calls, return_exceptions=True)

    await network.check_testnet()
    await network.close()


def test_a_seed_that_is_no_seed_is_named_and_not_shown() -> None:
    words = " ".join(PAYOUT_SEED.split()[-3:])

    with pytest.raises(ValueError, match="PAYOUT_SEED") as caught:
        EthereumKeys("PAYOUT_SEED", words)

    assert not WORDS & set("".join(traceback.format_exception(caught.value)).replace("'", " ").split())


def test_a_call_gives_up_before_the_loop_does() -> None:
    config = Config(database_url="")

    assert 3 * config.ethereum.estimate_seconds < config.ethereum.call_seconds < config.network_timeout_seconds


@pytest.mark.parametrize("failures", [(UNLISTED, UNLISTED), (UNLISTED, Failure(3, "execution reverted"))], ids=["unlisted", "listed later"])
@pytest.mark.parametrize("from_index", [None, 1], ids=["payout", "refund"])
async def test_a_receiver_that_fails_while_our_own_address_works_is_refused(
    provider: ScriptedProvider, network: EthereumNetwork, from_index: int | None, failures: tuple[Failure, ...]
) -> None:
    provider.answers["eth_estimateGas"] = estimate_for(NEW_ADDRESS, *failures)

    with pytest.raises(RejectedError, match=f"{NEW_ADDRESS} cannot take the transfer, although {network.payout_address()} can"):
        await network.sign(Transfer(from_index, NEW_ADDRESS, AMOUNT))

    assert provider.asked["eth_estimateGas"] == 3


async def test_a_receiver_that_makes_the_estimate_too_slow_is_refused_in_time(provider: ScriptedProvider) -> None:
    network = network_on(provider, estimate_seconds=2)
    provider.answers["eth_estimateGas"] = estimate_for(NEW_ADDRESS, SILENCE, SILENCE)

    with pytest.raises(RejectedError, match="cannot take the transfer, although"):
        await network.sign(Transfer(None, NEW_ADDRESS, AMOUNT))

    await network.close()


async def test_an_outage_that_ends_between_two_estimates_costs_nothing(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_estimateGas"] = estimate_for(NEW_ADDRESS, UNLISTED, "0x5208")

    assert (await network.sign(Transfer(None, NEW_ADDRESS, AMOUNT))).amount == AMOUNT


@pytest.mark.parametrize("failure", [UNLISTED, Failure(3, "execution reverted")], ids=["unlisted", "listed"])
async def test_an_estimate_that_also_fails_for_our_own_address_is_an_outage(
    provider: ScriptedProvider, network: EthereumNetwork, failure: Failure
) -> None:
    provider.answers["eth_estimateGas"] = estimate_for(NEW_ADDRESS, UNLISTED, others=failure)

    with pytest.raises(ProviderUnavailableError):
        await network.sign(Transfer(None, NEW_ADDRESS, AMOUNT))


async def test_a_node_that_stands_still_ends_no_read_also_after_a_restart(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_getBlockByNumber"] = block(NEWEST_BLOCK_SECONDS + 60)
    stopped = await network.find_deposits([SOMEBODY], None)
    assert (stopped.cursor.split(":")[0], stopped.is_complete) == ("100", False)

    restarted = network_on(provider)
    provider.asked.clear()
    assert await restarted.find_deposits([SOMEBODY], stopped.cursor) == stopped
    assert provider.asked == Counter({"eth_blockNumber": 1})

    provider.answers |= {"eth_blockNumber": "0x65", "eth_getBlockByNumber": block()}
    assert (await restarted.find_deposits([SOMEBODY], stopped.cursor)).is_complete
    await restarted.close()


async def test_skipped_slots_do_not_hold_a_read_open(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_getBlockByNumber"] = block(8 * SLOT_SECONDS)

    assert (await network.find_deposits([SOMEBODY], None)).is_complete


async def test_a_newest_block_of_unknown_age_ends_no_read_until_the_next_one(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    waiting = await network.find_deposits([SOMEBODY], "100:0x1")
    assert not waiting.is_complete

    provider.answers["eth_blockNumber"] = "0x65"
    assert (await network.find_deposits([SOMEBODY], waiting.cursor)).is_complete


async def test_a_read_that_runs_out_of_time_keeps_the_blocks_it_has(provider: ScriptedProvider) -> None:
    network = network_on(provider, seconds=3)

    def up_to_block_95(number: str, _with_transactions: object) -> object:
        return SILENCE if int(number, 16) > 95 else block()

    provider.answers["eth_getBlockByNumber"] = up_to_block_95
    reading = await network.find_deposits([SOMEBODY], "90:")

    assert (reading.cursor.split(":")[0], reading.is_complete) == ("95", False)
    await network.close()


async def test_a_read_without_new_blocks_asks_only_for_the_newest_one(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    first = await network.find_deposits([SOMEBODY], None)
    cursor = first.cursor
    assert first.is_complete

    provider.asked.clear()
    await network.find_deposits([SOMEBODY], cursor)
    assert provider.asked == Counter({"eth_blockNumber": 1})

    provider.answers["eth_blockNumber"] = "0x65"
    provider.asked.clear()
    await network.find_deposits([SOMEBODY], cursor)
    assert provider.asked == Counter({"eth_blockNumber": 1, "eth_getBlockByNumber": 1})
