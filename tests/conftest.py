import asyncio
import shutil
import subprocess
import time
import uuid
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import asyncpg
import pytest
from interfering_network import CRASH_POINTS, InterferingNetwork, crash
from stage import Stage, staged
from tcp_switch import TcpSwitch

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

POSTGRES_IMAGE = "postgres:17-alpine"
POSTGRES_PASSWORD = uuid.uuid4().hex
POSTGRES_DATA = "/var/lib/postgresql/data"
POSTGRES_DATA_LIMIT = "512m"
POSTGRES_LIFETIME_SECONDS = 3600
READY_TIMEOUT_SECONDS = 60


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--networks", choices=("memory", "local"), default="memory")


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--networks") == "local":
        pytest.exit("Full mode has no local networks yet, so nothing was tested.", returncode=1)


def _docker(*arguments: str) -> str:
    executable = shutil.which("docker")

    if executable is None:
        pytest.fail("Docker is required for the database tests, but the docker command was not found.", pytrace=False)

    result = subprocess.run([executable, *arguments], capture_output=True, text=True, check=False)  # noqa: S603 - fixed arguments, no outside input

    if result.returncode != 0:
        pytest.fail(f"Docker is required for the database tests, but `docker {arguments[0]}` failed: {result.stderr.strip()}", pytrace=False)

    return result.stdout.strip()


def _wait_until_ready(container: str) -> None:
    executable = shutil.which("docker") or "docker"
    probe = [executable, "exec", container, "pg_isready", "--host", "127.0.0.1", "--username", "postgres"]
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS

    while subprocess.run(probe, capture_output=True, check=False).returncode != 0:  # noqa: S603 - fixed arguments, no outside input
        if time.monotonic() > deadline:
            pytest.fail(f"Postgres in Docker was not ready after {READY_TIMEOUT_SECONDS} seconds.", pytrace=False)

        time.sleep(0.2)


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    _docker("info", "--format", "{{.ServerVersion}}")
    container = f"cambista-test-{uuid.uuid4().hex[:12]}"
    _docker(
        "run",
        "--detach",
        "--rm",
        "--name",
        container,
        "--publish",
        "127.0.0.1::5432",
        "--env",
        f"POSTGRES_PASSWORD={POSTGRES_PASSWORD}",
        "--tmpfs",
        f"{POSTGRES_DATA}:size={POSTGRES_DATA_LIMIT}",
        "--entrypoint",
        "timeout",
        POSTGRES_IMAGE,
        "-s",
        "INT",
        str(POSTGRES_LIFETIME_SECONDS),
        "docker-entrypoint.sh",
        "postgres",
    )

    try:
        _wait_until_ready(container)
        address = _docker("port", container, "5432/tcp").splitlines()[0]

        yield f"postgresql://postgres:{POSTGRES_PASSWORD}@{address}/postgres"
    finally:
        _docker("rm", "--force", "--volumes", container)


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


@pytest.fixture
async def stage(database_url: str) -> AsyncIterator[Stage]:
    async with staged(database_url) as ready:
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
def network(stage: Stage) -> InterferingNetwork:
    return InterferingNetwork(stage.networks["ETH"])
