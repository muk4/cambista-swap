import asyncio
import logging
import traceback
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
import test_ethereum_provider
import test_solana_provider
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED, SOMEBODY
from paid_from import unpaid
from provider_calls import every_call
from scripted_provider import API_KEY, PLENTY_SECONDS, Failure, ScriptedProvider, config_on, scripted_provider

from cambista.chains.base import OtherNetworkDataError, ProviderUnavailableError, Transfer
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.sol.keys import SolanaKeys
from cambista.config import Config
from cambista.main import ethereum_network, solana_network

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from cambista.chains.eth.network import EthereumNetwork
    from cambista.chains.sol.network import SolanaNetwork
    from cambista.seed_keys import SeedKeys

pytestmark = pytest.mark.anyio

WORDS = {*PAYOUT_SEED.split(), *DEPOSIT_SEED.split()}
OWN = {"ETH": (SOMEBODY, test_ethereum_provider.TX), "SOL": (test_solana_provider.SENDER, test_solana_provider.TX)}
CALLS = {asset: every_call(address, tx) for asset, (address, tx) in OWN.items()}
STARTS: dict[str, Callable[[Config], EthereumNetwork | SolanaNetwork]] = {"ETH": ethereum_network, "SOL": solana_network}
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


@pytest.fixture
async def provider() -> AsyncIterator[ScriptedProvider]:
    async with scripted_provider({**test_ethereum_provider.ANSWERS, **test_solana_provider.ANSWERS}) as provider:
        yield provider


@pytest.mark.parametrize("asset", STARTS)
@pytest.mark.parametrize("call", CALLS["ETH"])
@pytest.mark.parametrize("outage", OUTAGES)
async def test_an_outage_is_told_apart_from_a_refusal_and_shows_no_secret(
    provider: ScriptedProvider, outage: str, call: str, asset: str, caplog: pytest.LogCaptureFixture
) -> None:
    OUTAGES[outage](provider)
    network = STARTS[asset](config_on(provider, seconds=0.3 if provider.is_silent else PLENTY_SECONDS))

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ProviderUnavailableError) as caught:
            await CALLS[asset][call](network)

        await network.close()

    told = "".join([*traceback.format_exception(caught.value), caplog.text])
    assert API_KEY not in told
    assert not WORDS & set(told.split())


@pytest.mark.parametrize("asset", STARTS)
@pytest.mark.parametrize("answer", ["0x", "0xzz", 5, [], {}, {"hash": 5}], ids=repr)
@pytest.mark.parametrize("call", CALLS["ETH"])
async def test_an_unreadable_answer_is_no_answer(provider: ScriptedProvider, call: str, answer: object, asset: str) -> None:
    provider.answers = dict.fromkeys(provider.answers, answer)
    network = STARTS[asset](config_on(provider))

    with pytest.raises(ProviderUnavailableError):
        await CALLS[asset][call](network)

    await network.close()


@pytest.mark.parametrize("asset", STARTS)
async def test_what_the_in_memory_network_saved_is_named_as_such(provider: ScriptedProvider, asset: str) -> None:
    network = STARTS[asset](config_on(provider))
    [address, tx] = OWN[asset]

    with pytest.raises(OtherNetworkDataError, match="empty database"):
        await network.find_deposits(unpaid(address), "5f2c:7")

    with pytest.raises(OtherNetworkDataError, match="empty database"):
        await network.tx_state(replace(tx, chain_data={}))

    with pytest.raises(OtherNetworkDataError, match="empty database"):
        await network.sign(Transfer(None, address, tx.amount, after={}))

    await network.close()


@pytest.mark.parametrize("asset", STARTS)
async def test_a_provider_that_is_not_there_is_unavailable(provider: ScriptedProvider, asset: str) -> None:
    provider.url = "http://127.0.0.1:9/v2"
    network = STARTS[asset](config_on(provider))

    with pytest.raises(ProviderUnavailableError) as caught:
        await network.check_testnet()

    assert API_KEY not in "".join(traceback.format_exception(caught.value))
    await network.close()


@pytest.mark.parametrize("asset", STARTS)
async def test_calls_that_were_given_up_do_not_stop_the_later_ones(provider: ScriptedProvider, asset: str) -> None:
    network = STARTS[asset](config_on(provider))

    for steps in range(60):
        calls = [asyncio.create_task(network.check_testnet()) for _ in range(5)]

        for _ in range(steps % 30):
            await asyncio.sleep(0)

        for call in calls:
            call.cancel()

        await asyncio.gather(*calls, return_exceptions=True)

    await network.check_testnet()
    await network.close()


@pytest.mark.parametrize("keys", [EthereumKeys, SolanaKeys])
def test_a_seed_that_is_no_seed_is_named_and_not_shown(keys: Callable[[str, str], SeedKeys]) -> None:
    with pytest.raises(ValueError, match="PAYOUT_SEED") as caught:
        keys("PAYOUT_SEED", " ".join(PAYOUT_SEED.split()[-3:]))

    assert not WORDS & set("".join(traceback.format_exception(caught.value)).replace("'", " ").split())


def test_a_call_gives_up_before_the_loop_does() -> None:
    config = Config(database_url="")

    assert 3 * config.ethereum.estimate_seconds < config.ethereum.call_seconds < config.network_timeout_seconds
    assert 3 * config.solana.check_seconds < config.solana.call_seconds < config.network_timeout_seconds
