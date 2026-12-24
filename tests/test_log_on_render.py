import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from scripted_provider import API_KEY, DEVNET_GENESIS_HASH, ScriptedProvider, in_turn, scripted_provider
from serving import PATIENCE_SECONDS
from test_behind_render import start_flags
from test_startup import free_port

import cambista

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Mapping

pytestmark = pytest.mark.anyio

KEYS = {"ALCHEMY_API_KEY": API_KEY, "PAYOUT_SEED": PAYOUT_SEED, "DEPOSIT_SEED": DEPOSIT_SEED}
STARTED = "Uvicorn running"
NO_REAL_NETWORK = "No real network is configured"
SERVER = """
import os
from dataclasses import replace

from cambista import main

load_config = main.load_config


def load_local_config(environment):
    config = load_config(environment)
    url = os.environ["LOCAL_PROVIDER"]
    ethereum, solana = replace(config.ethereum, provider_url=url), replace(config.solana, provider_url=url)

    return replace(config, price_url=url, ethereum=ethereum, solana=solana, network_loop_seconds=0.1)


main.load_config = load_local_config
create = main.create_app_from_environment
"""


@pytest.fixture
async def provider() -> AsyncIterator[ScriptedProvider]:
    async with scripted_provider() as provider:
        yield provider


@asynccontextmanager
async def started(database_url: str, directory: Path, provider: ScriptedProvider, keys: Mapping[str, str]) -> AsyncGenerator[asyncio.StreamReader]:
    (directory / "served.py").write_text(SERVER, encoding="utf-8")
    environment = {
        **{name: value for name, value in os.environ.items() if name not in {*KEYS, "MEMORY_NETWORKS"}},
        **keys,
        "PYTHONPATH": str(Path(cambista.__path__[0]).parent),
        "DATABASE_URL": database_url,
        "RENDER": "true",
        "LOCAL_PROVIDER": provider.url,
    }
    arguments = ["-m", "uvicorn", "served:create", "--factory", "--app-dir", str(directory), "--port", str(free_port()), *start_flags()]
    process = await asyncio.create_subprocess_exec(sys.executable, *arguments, env=environment, stderr=asyncio.subprocess.PIPE)
    assert process.stderr is not None

    try:
        yield process.stderr
    finally:
        process.kill()
        await process.wait()


async def read_until(log: asyncio.StreamReader, *wanted: str) -> str:
    said = ""

    async with asyncio.timeout(PATIENCE_SECONDS):
        while not all(text in said for text in wanted):
            line = await log.readline()
            assert line, said
            said += line.decode()

    return said


async def test_the_log_says_once_which_networks_are_on_and_shows_no_secret(database_url: str, tmp_path: Path, provider: ScriptedProvider) -> None:
    async with started(database_url, tmp_path, provider, KEYS) as log:
        said = await read_until(log, STARTED, "ETH is on", "SOL is on")

    assert (said.count("ETH is on"), said.count("SOL is on"), NO_REAL_NETWORK in said) == (1, 1, False)
    assert API_KEY not in said
    assert provider.url not in said
    assert not {*PAYOUT_SEED.split(), *DEPOSIT_SEED.split()} & set(said.split())


async def test_a_network_that_answers_later_is_said_to_be_on_only_then(database_url: str, tmp_path: Path, provider: ScriptedProvider) -> None:
    provider.answers["getGenesisHash"] = in_turn(None, None, DEVNET_GENESIS_HASH)

    async with started(database_url, tmp_path, provider, KEYS) as log:
        said = await read_until(log, STARTED, "SOL is on")

    assert said.index("The SOL network does not answer") < said.index("SOL is on")
    assert said.count("SOL is on") == 1


async def test_the_log_says_that_no_real_network_is_configured(database_url: str, tmp_path: Path, provider: ScriptedProvider) -> None:
    async with started(database_url, tmp_path, provider, {}) as log:
        said = await read_until(log, STARTED)

    assert said.count(NO_REAL_NETWORK) == 1
    assert "is on" not in said
