import asyncio
import os
import socket
import struct
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from database_session import first_column
from httpx import AsyncClient
from interfering_network import InterferingNetwork
from network_line import DistantNetwork, network_line
from serving import PATIENCE_SECONDS, eventually
from swapping import create, price_of_eth
from test_behind_render import SECONDS_BEFORE_RENDER_KILLS, start_flags, wait_until_it_listens
from test_startup import free_port
from together import together

import cambista
from cambista.main import memory_networks

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping

    from cambista.chains.base import ChainAdapter
    from cambista.chains.memory import MemoryNetwork

pytestmark = pytest.mark.anyio

START_DELAY_SECONDS = 10
SLOW_CALL_SECONDS = 0.5
CONNECTIONS_OF_THE_OLD_COPY = "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'old' AND datname = current_database()"
RESET_ON_CLOSE = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)
UNFINISHED_REQUEST = b"POST /swaps HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{"


@dataclass(frozen=True)
class DeployedCopy:
    port: int
    process: asyncio.subprocess.Process
    client: AsyncClient

    def ask_to_stop(self) -> None:
        if self.process.stdin is not None:
            self.process.stdin.write(b"stop\n")

    async def wait_until_it_ends(self) -> None:
        async with asyncio.timeout(SECONDS_BEFORE_RENDER_KILLS):
            await self.process.wait()


def quick_flags() -> list[str]:
    flags = start_flags()
    flags[flags.index("--timeout-graceful-shutdown") + 1] = "1"

    return flags


@asynccontextmanager
async def deployed(name: str, database_url: str, networks: Mapping[str, ChainAdapter], start_delay: int = 0) -> AsyncGenerator[DeployedCopy]:
    port = free_port()
    tests = Path(__file__).parent
    arguments = ["-m", "uvicorn", "deployed_server:create", "--factory", "--port", str(port), *quick_flags()]

    async with network_line(networks) as network_line_port, AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
        environment = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(Path(cambista.__path__[0]).parent), str(tests)]),
            "DATABASE_URL": f"{database_url}?application_name={name}",
            "WORKERS_START_DELAY_SECONDS": str(start_delay),
            "NETWORK_LINE_PORT": str(network_line_port),
        }
        process = await asyncio.create_subprocess_exec(sys.executable, *arguments, env=environment, stdin=asyncio.subprocess.PIPE)

        try:
            await wait_until_it_listens(client)

            yield DeployedCopy(port, process, client)
        finally:
            if process.returncode is None:
                process.kill()

            await process.wait()


async def deploy_in_the_middle_of_a_swap(database_url: str, end: str, moment: str, call: str, sent_by_old: int) -> None:
    networks = memory_networks()
    seen_by_old, seen_by_new = ({asset: InterferingNetwork(network) for asset, network in networks.items()} for _ in range(2))
    is_reached, may_go_on = asyncio.Event(), asyncio.Event()

    async def wait_for_the_new_copy() -> None:
        is_reached.set()
        await may_go_on.wait()

    for network in seen_by_old.values():
        getattr(network, moment)[call] = wait_for_the_new_copy

    async with deployed("old", database_url, seen_by_old) as old:
        await price_of_eth(old.client, "20")
        paying, waiting = [(await create(old.client)).json() for _ in range(2)]
        deposit(networks, paying)
        networks["ETH"].mine(6)

        async with asyncio.timeout(PATIENCE_SECONDS):
            await is_reached.wait()

        async with deployed("new", database_url, seen_by_new, START_DELAY_SECONDS) as new:
            created = (await create(new.client)).json()
            assert [network.calls for network in seen_by_new.values()] == [[], []]

            if end == "kill":
                old.process.kill()
            else:
                old.ask_to_stop()
                asyncio.get_running_loop().call_later(SLOW_CALL_SECONDS, may_go_on.set)

            await old.wait_until_it_ends()
            assert len(networks["SOL"].received(paying["payout_address"])) == sent_by_old
            await eventually(lambda: is_only(database_url, CONNECTIONS_OF_THE_OLD_COPY, 0))

            await finish(database_url, networks, waiting, created)

    sent = list(networks["SOL"].received(paying["payout_address"]))
    assert len(sent) == 3
    assert sent == await first_column(database_url, "SELECT tx_hash FROM payment_txs ORDER BY id")


def deposit(networks: Mapping[str, MemoryNetwork], swap: Mapping[str, str]) -> None:
    networks["ETH"].pay(swap["deposit_address"], Decimal(swap["deposit_amount"]))


async def finish(database_url: str, networks: Mapping[str, MemoryNetwork], *unpaid: Mapping[str, str]) -> None:
    for swap in unpaid:
        deposit(networks, swap)

    async def all_completed() -> bool:
        for network in networks.values():
            network.mine()

        return await is_only(database_url, "SELECT count(*) FROM swaps WHERE status <> 'completed'", 0)

    await eventually(all_completed, START_DELAY_SECONDS + PATIENCE_SECONDS)


async def is_only(database_url: str, query: str, value: int) -> bool:
    return await first_column(database_url, query) == [value]


@pytest.mark.parametrize("is_reset", [False, True])
async def test_the_network_line_survives_a_caller_that_asks_nothing(is_reset: bool) -> None:  # noqa: FBT001 - a test case value
    networks = memory_networks()

    async with network_line(networks) as port:
        with socket.create_connection(("127.0.0.1", port)) as caller:
            if is_reset:
                caller.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, RESET_ON_CLOSE)

            await asyncio.sleep(0.05)

        reading = await DistantNetwork("ETH", networks["ETH"], port).find_deposits([], None)
        assert reading.deposits == []


async def stop_during_a_request_that_never_ends(database_url: str) -> None:
    async with deployed("old", database_url, memory_networks()) as old:
        _, writer = await asyncio.open_connection("127.0.0.1", old.port)
        writer.write(UNFINISHED_REQUEST)
        await writer.drain()
        await old.client.get("/health")
        old.ask_to_stop()
        await old.wait_until_it_ends()
        writer.close()


async def test_a_deployment_loses_nothing_and_ends_the_old_copy(new_database: Callable[[], Awaitable[str]]) -> None:
    databases = [await new_database() for _ in range(5)]

    await together(
        {
            "killed after deposit_state": deploy_in_the_middle_of_a_swap(databases[0], "kill", "after", "deposit_state", 0),
            "killed before broadcast": deploy_in_the_middle_of_a_swap(databases[1], "kill", "before", "broadcast", 0),
            "killed after broadcast": deploy_in_the_middle_of_a_swap(databases[2], "kill", "after", "broadcast", 1),
            "stopped before broadcast": deploy_in_the_middle_of_a_swap(databases[3], "stop", "before", "broadcast", 1),
            "stopped during a request that never ends": stop_during_a_request_that_never_ends(databases[4]),
        }
    )
