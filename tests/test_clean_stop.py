import asyncio
import time
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import first_column
from interfering_network import InterferingNetwork
from serving import eventually, outside_world
from swapping import PAYOUT_SOL, create, swapping

from cambista.config import Config
from cambista.main import memory_networks

if TYPE_CHECKING:
    from interfering_network import Interference

    from cambista.chains.memory import MemoryNetwork

pytestmark = pytest.mark.anyio

LONG_SECONDS = 60
PATIENT = Config(database_url="", database_connect_timeout_seconds=LONG_SECONDS)
QUICK = replace(PATIENT, network_loop_seconds=0.02, network_timeout_seconds=LONG_SECONDS)
RARELY = replace(PATIENT, network_loop_seconds=LONG_SECONDS, memory_block_seconds=LONG_SECONDS)
AT_ONCE_SECONDS = 5
SLOW_CALL_SECONDS = 0.5


async def slow() -> None:
    await asyncio.sleep(SLOW_CALL_SECONDS)


async def never() -> None:
    await asyncio.Event().wait()


async def stop_during_a_payout(database_url: str, call: str, interference: Interference, config: Config = QUICK) -> tuple[MemoryNetwork, float]:
    networks = memory_networks()
    network = InterferingNetwork(networks["SOL"])
    network.before[call] = interference
    outside = replace(outside_world(), networks={"ETH": networks["ETH"], "SOL": network})

    async with swapping(database_url, outside=outside, config=config) as client:
        swap = (await create(client)).json()
        networks["ETH"].pay(swap["deposit_address"], Decimal(swap["deposit_amount"]))
        networks["ETH"].mine(6)
        await eventually(lambda: asyncio.sleep(0, call in network.calls))
        stopping_at = time.monotonic()

    return networks["SOL"], time.monotonic() - stopping_at


@pytest.mark.parametrize("call", ["sign", "broadcast"])
async def test_a_stop_lets_a_payout_that_has_begun_go_out(database_url: str, call: str) -> None:
    network, stopped_after = await stop_during_a_payout(database_url, call, slow)
    saved = await first_column(database_url, "SELECT tx_hash FROM payment_txs")

    assert len(saved) == 1
    assert list(network.received(PAYOUT_SOL)) == saved
    assert stopped_after < SLOW_CALL_SECONDS + AT_ONCE_SECONDS


@pytest.mark.parametrize("call", ["find_deposits", "sign", "broadcast"])
async def test_a_stop_does_not_wait_forever_for_a_network_that_never_answers(database_url: str, call: str) -> None:
    grace = 0.3
    _, stopped_after = await stop_during_a_payout(database_url, call, never, replace(QUICK, loop_stop_grace_seconds=grace))

    assert grace <= stopped_after < grace + AT_ONCE_SECONDS


@pytest.mark.parametrize("config", [RARELY, replace(RARELY, workers_start_delay_seconds=3600)])
async def test_a_stop_does_not_wait_for_loops_between_their_passes(database_url: str, config: Config) -> None:
    async with swapping(database_url, config=config):
        await asyncio.sleep(0.3)
        stopping_at = time.monotonic()

    assert time.monotonic() - stopping_at < AT_ONCE_SECONDS
