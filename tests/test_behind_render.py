import asyncio
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from httpx import AsyncClient, TransportError
from serving import PATIENCE_SECONDS
from test_startup import free_port

import cambista
from cambista.config import Config, load_config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

pytestmark = pytest.mark.anyio

BLUEPRINT = (Path(__file__).parent.parent / "render.yaml").read_text(encoding="utf-8")
SERVER = """
import os

from fastapi import FastAPI

from cambista.bot_check.memory import MemoryBotCheck
from cambista.config import load_config
from cambista.main import Outside, create_app
from cambista.prices.memory import MemoryPrices


def create() -> FastAPI:
    return create_app(load_config(os.environ), Outside(MemoryPrices({}), MemoryBotCheck("")))
"""
LOCAL_ENVIRONMENT = (Path(__file__).parent.parent / "local.env").read_text(encoding="utf-8")
SECONDS_BEFORE_RENDER_KILLS = 30
PROXY_HEADER = "CF-Connecting-IP"
VISITOR = "203.0.113.5"


def start_flags() -> list[str]:
    command = re.findall(r"startCommand: .* uvicorn \S+ --factory --host \S+ --port \$PORT(.*)", BLUEPRINT)

    return str(command[0]).split()


@asynccontextmanager
async def on_render(database_url: str, directory: Path) -> AsyncGenerator[AsyncClient]:
    (directory / "served.py").write_text(SERVER, encoding="utf-8")
    port = free_port()
    environment = {
        **os.environ,
        "PYTHONPATH": str(Path(cambista.__path__[0]).parent),
        "DATABASE_URL": database_url,
        "RENDER": "true",
        "FORWARDED_ALLOW_IPS": "*",
    }
    arguments = ["-m", "uvicorn", "served:create", "--factory", "--app-dir", str(directory), "--port", str(port), *start_flags()]
    process = await asyncio.create_subprocess_exec(sys.executable, *arguments, env=environment)

    try:
        async with AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            await wait_until_it_listens(client)

            yield client
    finally:
        process.kill()
        await process.wait()


async def wait_until_it_listens(client: AsyncClient) -> None:
    async with asyncio.timeout(PATIENCE_SECONDS):
        while True:
            try:
                await client.get("/health", headers={PROXY_HEADER: "192.0.2.1"})
            except TransportError:
                await asyncio.sleep(0.1)
            else:
                return


def start_delay(environment: Mapping[str, str]) -> float:
    return load_config({**environment, "DATABASE_URL": "postgresql://unused"}).workers_start_delay_seconds


def test_the_network_loops_start_after_3_minutes_on_render_and_right_away_locally() -> None:
    on_render = dict(re.findall(r'- key: (\S+)\s+value: "?([^"\s]+)"?', BLUEPRINT))
    locally = dict(line.split("=", 1) for line in LOCAL_ENVIRONMENT.splitlines())

    assert (start_delay(on_render), start_delay(locally)) == (180, 0)


def test_a_stop_fits_in_the_time_render_gives_it() -> None:
    flags = start_flags()
    requests = int(flags[flags.index("--timeout-graceful-shutdown") + 1])
    config = Config(database_url="")
    loops_and_migrations_and_pool = config.loop_stop_grace_seconds + 4 * config.database_connect_timeout_seconds

    assert requests + loops_and_migrations_and_pool < SECONDS_BEFORE_RENDER_KILLS


def test_a_claim_stops_waiting_for_its_transaction_before_a_stopping_copy_drops_the_request() -> None:
    flags = start_flags()
    requests = int(flags[flags.index("--timeout-graceful-shutdown") + 1])
    config = Config(database_url="")

    assert config.faucet.answer_wait_seconds + config.database_connect_timeout_seconds <= requests


async def test_a_forwarded_address_does_not_escape_the_limit_with_the_settings_of_render(database_url: str, tmp_path: Path) -> None:
    async with on_render(database_url, tmp_path) as client:
        answers = [await client.get("/nothing", headers={"X-Forwarded-For": f"198.51.100.{number}"}) for number in range(121)]

    assert [answer.status_code for answer in answers] == [404] * 120 + [429]


async def test_the_server_on_render_counts_the_address_cloudflare_wrote(database_url: str, tmp_path: Path) -> None:
    async with on_render(database_url, tmp_path) as client:
        headers = {PROXY_HEADER: VISITOR, "X-Forwarded-For": "198.51.100.9"}
        answers = [await client.get("/nothing", headers=headers) for _ in range(121)]
        other = await client.get("/nothing", headers={PROXY_HEADER: "198.51.100.9"})

    assert [answer.status_code for answer in answers] == [404] * 120 + [429]
    assert other.status_code == 404
