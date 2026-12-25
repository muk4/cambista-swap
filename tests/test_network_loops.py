import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from interfering_network import Crash, InterferingNetwork
from serving import eventually, outside_world
from swapping import create, swapping

from cambista.config import Config
from cambista.main import memory_networks
from cambista.tools.fake_deposit import fake_deposit

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

    from httpx import AsyncClient

    from cambista.chains.base import ChainAdapter

pytestmark = pytest.mark.anyio

QUICK = Config(database_url="", network_loop_seconds=0.02, loop_restart_delay_seconds=0.02, memory_block_seconds=0.02)
DELAY_SECONDS = 1


@asynccontextmanager
async def running(database_url: str, networks: Mapping[str, ChainAdapter], config: Config = QUICK) -> AsyncGenerator[AsyncClient]:
    async with swapping(database_url, outside=replace(outside_world(), networks=networks), config=config) as client:
        yield client


def calls_of_the_loops(network: InterferingNetwork) -> list[str]:
    return [call for call in network.calls if call not in {"check_testnet", "balance"}]


async def is_completed(client: AsyncClient, swap: Mapping[str, str]) -> bool:
    return (await client.get(f"/swaps/{swap['id']}")).json()["status"] == "completed"


async def test_one_faked_deposit_takes_the_whole_swap_to_the_end(database_url: str) -> None:
    networks = memory_networks()

    async with running(database_url, networks, replace(QUICK, memory_networks=True)) as client:
        swap = (await create(client)).json()
        said = await fake_deposit(client, f"http://localhost:4200/swap/{swap['id']}/", None)
        await eventually(lambda: is_completed(client, swap))

    assert said == f"0.01 ETH is on its way to {swap['deposit_address']}."
    assert [str(amount.normalize()) for amount in networks["SOL"].received(swap["payout_address"]).values()] == ["0.194"]


async def test_the_amount_of_a_faked_deposit_can_be_chosen(database_url: str) -> None:
    networks = memory_networks()

    async with running(database_url, networks) as client:
        swap = (await create(client)).json()
        await fake_deposit(client, swap["id"], "0.5")

        with pytest.raises(SystemExit, match="much ETH cannot be deposited"):
            await fake_deposit(client, swap["id"], "much")

    assert list(map(str, networks["ETH"].received(swap["deposit_address"]).values())) == ["0.5"]


async def test_a_deposit_can_be_faked_only_on_an_in_memory_network(database_url: str) -> None:
    networks = memory_networks()
    mixed = {"ETH": InterferingNetwork(networks["ETH"]), "SOL": networks["SOL"]}
    payment = {"asset": "ETH", "address": "memory-eth-1", "amount": "1"}

    async with running(database_url, mixed) as client:
        refused = await client.post("/memory/deposits", json=payment)

    assert (refused.status_code, refused.json()["fields"]) == (422, ["asset"])
    assert networks["ETH"].received("memory-eth-1") == {}


async def test_a_faked_deposit_has_the_same_body_limit_as_a_swap(database_url: str) -> None:
    networks = memory_networks()
    payment = {"asset": "ETH", "address": "x" * QUICK.max_request_body_bytes, "amount": "1"}

    async with running(database_url, networks) as client:
        refused = await client.post("/memory/deposits", json=payment)

    assert refused.status_code == 422
    assert networks["ETH"].received(payment["address"]) == {}


async def test_a_server_without_in_memory_networks_has_no_way_to_fake_a_deposit(database_url: str) -> None:
    networks = memory_networks()
    others = {asset: InterferingNetwork(network) for asset, network in networks.items()}

    async with running(database_url, others, replace(QUICK, memory_networks=True)) as client:
        swap = (await create(client)).json()

        with pytest.raises(SystemExit, match="does not run on in-memory networks"):
            await fake_deposit(client, swap["id"], None)

        with pytest.raises(SystemExit, match="no such swap"):
            await fake_deposit(client, "8f14e45f-ceea-467a-9b36-2a1b1c9d0e11", None)

    assert networks["ETH"].received(swap["deposit_address"]) == {}


async def test_the_network_loops_start_after_the_delay_while_the_api_and_the_prices_work_right_away(database_url: str) -> None:
    networks = {asset: InterferingNetwork(network) for asset, network in memory_networks().items()}
    started_at = time.monotonic()

    async with running(database_url, networks, replace(QUICK, workers_start_delay_seconds=DELAY_SECONDS)) as client:
        assert (await create(client)).status_code == 201
        assert time.monotonic() - started_at < DELAY_SECONDS
        assert [calls_of_the_loops(network) for network in networks.values()] == [[]] * len(networks)

        await eventually(lambda: asyncio.sleep(0, all(calls_of_the_loops(network) for network in networks.values())))

    assert time.monotonic() - started_at >= DELAY_SECONDS


async def test_a_crashed_network_loop_starts_again_without_waiting_for_the_delay_again(database_url: str) -> None:
    networks = {asset: InterferingNetwork(network) for asset, network in memory_networks().items()}
    crashed_at: list[float] = []

    async def crash_once() -> None:
        networks["ETH"].before.clear()
        crashed_at.append(time.monotonic())
        raise Crash

    networks["ETH"].before["find_deposits"] = crash_once

    async with running(database_url, networks, replace(QUICK, workers_start_delay_seconds=DELAY_SECONDS)):
        await eventually(lambda: asyncio.sleep(0, networks["ETH"].calls.count("find_deposits") > 1))
        restarted_after = time.monotonic() - crashed_at[0]

    assert restarted_after < DELAY_SECONDS / 2


async def test_a_network_that_fails_is_tried_again_and_does_not_stop_the_other_one(database_url: str) -> None:
    networks = {asset: InterferingNetwork(network) for asset, network in memory_networks().items()}

    async def fail() -> None:
        message = "the provider is down"
        raise ConnectionError(message)

    networks["ETH"].before["find_deposits"] = fail

    async with running(database_url, networks):
        await eventually(lambda: asyncio.sleep(0, all(network.calls.count("find_deposits") > 2 for network in networks.values())))
