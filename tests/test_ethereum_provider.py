import asyncio
import logging
import traceback
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED, SOMEBODY
from scripted_provider import API_KEY, Failure, ScriptedProvider, scripted_provider

from cambista.chains.base import Deposit, ProviderUnavailableError, RejectedError, SignedTx, Transfer, TxKind, TxState, WrongNetworkError
from cambista.chains.eth.keys import EthereumKeys
from cambista.config import Config
from cambista.main import ethereum_network

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from cambista.chains.eth.network import EthereumNetwork

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
TX = SignedTx("0x" + "12" * 32, b"\x02", {"from": SOMEBODY, "nonce": "0"}, AMOUNT)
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
    "no json": lambda provider: vars(provider).update(raw_answer="<html>"),
    "no answer in time": lambda provider: vars(provider).update(delay_seconds=1),
}


def network_on(provider: ScriptedProvider, seconds: float = 0.3) -> EthereumNetwork:
    config = Config(database_url="", alchemy_api_key=API_KEY, payout_seed=PAYOUT_SEED, deposit_seed=DEPOSIT_SEED)

    return ethereum_network(replace(config, ethereum=replace(config.ethereum, provider_url=provider.url, call_seconds=seconds)))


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
            "eth_getBlockByNumber": {"hash": "0x1", "parentHash": "0x1", "transactions": []},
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

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderUnavailableError) as caught:
        await CALLS[call](network)

    with caplog.at_level(logging.DEBUG):
        await network.close()

    told = "".join([*traceback.format_exception(caught.value), caplog.text])
    assert API_KEY not in told
    assert not WORDS & set(told.split())


async def test_a_provider_that_is_not_there_is_unavailable(provider: ScriptedProvider) -> None:
    provider.url = "http://127.0.0.1:9/v2"
    network = network_on(provider, seconds=5)

    with pytest.raises(ProviderUnavailableError) as caught:
        await network.check_testnet()

    assert API_KEY not in "".join(traceback.format_exception(caught.value))
    await network.close()


async def test_a_key_repeated_by_the_provider_is_not_passed_on(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_sendRawTransaction"] = Failure(-32000, f"no access for {API_KEY}")

    with pytest.raises(RejectedError, match="no access") as caught:
        await network.broadcast(TX)

    assert API_KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("said", "is_in_a_block", "is_refused"),
    [
        ("already known", False, False),
        ("AlreadyKnown", False, False),
        ("nonce too low: next nonce 5, tx nonce 4", True, False),
        ("nonce too low: next nonce 5, tx nonce 4", False, True),
        ("insufficient funds for gas * price + value", False, True),
        ("replacement transaction underpriced", False, True),
    ],
)
async def test_only_a_transaction_the_network_does_not_have_is_refused(
    provider: ScriptedProvider, network: EthereumNetwork, said: str, *, is_in_a_block: bool, is_refused: bool
) -> None:
    provider.answers["eth_sendRawTransaction"] = Failure(-32000, said)
    provider.answers["eth_getTransactionReceipt"] = {"blockNumber": "0x1"} if is_in_a_block else None

    if is_refused:
        with pytest.raises(RejectedError):
            await network.broadcast(TX)
    else:
        await network.broadcast(TX)


async def test_a_missing_answer_is_never_taken_for_a_dead_transaction(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)

    provider.answers["eth_getTransactionCount"] = "0x5"
    assert await network.tx_state(TX) == TxState(TxKind.UNKNOWN)


async def test_a_block_that_later_blocks_are_not_built_on_confirms_nothing(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_getTransactionReceipt"] = {"blockNumber": "0x1", "blockHash": "0x1", "status": "0x1"}
    assert (await network.tx_state(TX)).kind is TxKind.CONFIRMED

    provider.answers["eth_getTransactionReceipt"] = {"blockNumber": "0x1", "blockHash": "0x2", "status": "0x1"}
    assert await network.tx_state(TX) == TxState(TxKind.PENDING, 5)


async def test_another_chain_is_a_wrong_network(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    await network.check_testnet()
    provider.answers["eth_chainId"] = "0x1"

    with pytest.raises(WrongNetworkError, match="chain 1 instead of 11155111"):
        await network.check_testnet()


async def test_calls_that_were_given_up_do_not_stop_the_later_ones(provider: ScriptedProvider) -> None:
    network = network_on(provider, seconds=2)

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

    assert config.ethereum.call_seconds < config.network_timeout_seconds


async def test_a_read_without_new_blocks_asks_only_for_the_newest_one(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    _, cursor = await network.find_deposits([SOMEBODY], None)
    provider.asked.clear()
    await network.find_deposits([SOMEBODY], cursor)
    assert provider.asked == Counter({"eth_blockNumber": 1})

    provider.answers["eth_blockNumber"] = "0x65"
    provider.asked.clear()
    await network.find_deposits([SOMEBODY], cursor)
    assert provider.asked == Counter({"eth_blockNumber": 1, "eth_getBlockByNumber": 1})
