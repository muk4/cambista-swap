from collections import Counter
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from local_ethereum import SOMEBODY
from scripted_provider import API_KEY, Failure, ScriptedProvider, config_on, scripted_provider

from cambista.chains.base import RejectedError, SignedTx, TxKind, TxState, WrongNetworkError
from cambista.main import ethereum_network

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cambista.chains.eth.network import EthereumNetwork

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
TX = SignedTx("0x" + "12" * 32, b"\x02", {"from": SOMEBODY, "nonce": "0"}, AMOUNT)
ANSWERS: dict[str, object] = {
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


def network_on(provider: ScriptedProvider, seconds: float = 0.3) -> EthereumNetwork:
    return ethereum_network(config_on(provider, seconds))


@pytest.fixture
async def provider() -> AsyncIterator[ScriptedProvider]:
    async with scripted_provider() as provider:
        provider.answers |= ANSWERS

        yield provider


@pytest.fixture
async def network(provider: ScriptedProvider) -> AsyncIterator[EthereumNetwork]:
    network = network_on(provider)

    yield network

    await network.close()


async def test_a_key_repeated_by_the_provider_is_not_passed_on(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    provider.answers["eth_sendRawTransaction"] = Failure(-32000, f"no access for {API_KEY}")

    with pytest.raises(RejectedError, match="no access") as caught:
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


async def test_a_read_without_new_blocks_asks_only_for_the_newest_one(provider: ScriptedProvider, network: EthereumNetwork) -> None:
    _, cursor = await network.find_deposits([SOMEBODY], None)
    provider.asked.clear()
    await network.find_deposits([SOMEBODY], cursor)
    assert provider.asked == Counter({"eth_blockNumber": 1})

    provider.answers["eth_blockNumber"] = "0x65"
    provider.asked.clear()
    await network.find_deposits([SOMEBODY], cursor)
    assert provider.asked == Counter({"eth_blockNumber": 1, "eth_getBlockByNumber": 1})
