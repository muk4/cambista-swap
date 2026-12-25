import asyncio
import uuid
from contextlib import ExitStack
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlsplit

import asyncpg
import pytest
from bitcoin_switch import WITH_BITCOIN
from bot_check_switch import switch_bot_check
from containers import container, run_docker, wait_until
from interfering_network import CRASH_POINTS, InterferingNetwork, crash
from local_networks import local_networks, started
from solana_control import validator
from stage import Stage, staged
from tcp_switch import TcpSwitch

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

    from controlled_network import ControlledNetwork
    from local_networks import LocalNetworks
    from stage import Copy

POSTGRES_IMAGE = "postgres:17-alpine"
POSTGRES_PASSWORD = uuid.uuid4().hex
POSTGRES_DATA = "/var/lib/postgresql/data"
POSTGRES_DATA_LIMIT = "512m"
LOCAL_MODE = "local"
VALIDATOR_URL = pytest.StashKey[str]()


class Worker(Protocol):
    config: pytest.Config
    workerinput: dict[str, object]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--networks", choices=("memory", LOCAL_MODE), default="memory")
    parser.addoption("--restart-seed", type=int, action="append", help="seed of the test that kills the server, may be given many times")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "both_modes: runs on in-memory networks, and on local networks with --networks=local")
    config.addinivalue_line("markers", "local_only: needs local networks, so it runs only with --networks=local")


def pytest_sessionstart(session: pytest.Session) -> None:
    config = session.config
    from_the_first_process = getattr(config, "workerinput", None)

    if from_the_first_process is not None:
        config.stash[VALIDATOR_URL] = from_the_first_process["validator_url"]
    elif config.getoption("--networks") == LOCAL_MODE:
        running = ExitStack()
        config.add_cleanup(running.close)
        config.stash[VALIDATOR_URL] = running.enter_context(validator())


def pytest_configure_node(node: Worker) -> None:
    node.workerinput["validator_url"] = node.config.stash.get(VALIDATOR_URL, "")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    def is_selected(item: pytest.Item) -> bool:
        is_local_only = item.get_closest_marker("local_only") is not None

        if config.getoption("--networks") == LOCAL_MODE:
            return is_local_only or item.get_closest_marker("both_modes") is not None

        return not is_local_only

    config.hook.pytest_deselected(items=[item for item in items if not is_selected(item)])
    items[:] = filter(is_selected, items)


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    options = ["--tmpfs", f"{POSTGRES_DATA}:size={POSTGRES_DATA_LIMIT}", "--env", f"POSTGRES_PASSWORD={POSTGRES_PASSWORD}"]

    with container(POSTGRES_IMAGE, "docker-entrypoint.sh postgres", 5432, options) as (name, address):
        probe = ("exec", name, "pg_isready", "--host", "127.0.0.1", "--username", "postgres")
        wait_until("Postgres", lambda: run_docker(*probe).returncode == 0)

        yield f"postgresql://postgres:{POSTGRES_PASSWORD}@{address}/postgres?sslmode=disable"


@pytest.fixture(autouse=True)
def bot_check_turned_on(monkeypatch: pytest.MonkeyPatch) -> None:
    switch_bot_check(monkeypatch, is_on=True)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _execute(postgres_url: str, statement: str) -> None:
    connection = await asyncpg.connect(postgres_url)

    try:
        await connection.execute(statement)
    finally:
        await connection.close()


@pytest.fixture
async def new_database(postgres_url: str) -> AsyncIterator[Callable[[], Awaitable[str]]]:
    names: list[str] = []

    async def create() -> str:
        name = f"test_{uuid.uuid4().hex}"
        await _execute(postgres_url, f'CREATE DATABASE "{name}"')
        names.append(name)

        return urlsplit(postgres_url)._replace(path=f"/{name}").geturl()

    yield create

    for name in names:
        await _execute(postgres_url, f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture
async def database_url(new_database: Callable[[], Awaitable[str]]) -> str:
    return await new_database()


@pytest.fixture(scope="session")
def local_starts(request: pytest.FixtureRequest) -> Iterator[LocalNetworks]:
    if request.config.getoption("--networks") == LOCAL_MODE:
        with local_networks(request.config.stash[VALIDATOR_URL]) as starts:
            yield starts
    else:
        yield {}


@pytest.fixture
async def networks(local_starts: LocalNetworks) -> AsyncIterator[dict[str, ControlledNetwork]]:
    async with started(local_starts) as networks:
        yield networks


@pytest.fixture(params=[asset.code for asset in WITH_BITCOIN.offered])
def network(networks: dict[str, ControlledNetwork], request: pytest.FixtureRequest) -> ControlledNetwork:
    return networks[request.param]


@pytest.fixture
async def stage(database_url: str, networks: dict[str, ControlledNetwork]) -> AsyncIterator[Stage]:
    async with staged(database_url, networks) as ready:
        yield ready


@pytest.fixture(params=CRASH_POINTS, ids="-".join)
async def crashing_network(stage: Stage, request: pytest.FixtureRequest) -> InterferingNetwork:
    moment, call = request.param
    network = InterferingNetwork(stage.networks["ETH"])
    getattr(network, moment)[call] = crash

    return network


@pytest.fixture
async def database_switch(database_url: str) -> AsyncIterator[TcpSwitch]:
    switch = TcpSwitch(database_url)
    await switch.start()

    try:
        yield switch
    finally:
        async with asyncio.timeout(5):
            await switch.stop()


@pytest.fixture
def eth(stage: Stage) -> InterferingNetwork:
    return InterferingNetwork(stage.networks["ETH"])


@pytest.fixture
async def copy(stage: Stage, eth: InterferingNetwork) -> AsyncIterator[Copy]:
    async with stage.copy(ETH=eth) as running:
        yield running


@pytest.fixture
async def swap(stage: Stage) -> dict[str, str]:
    return await stage.create()
