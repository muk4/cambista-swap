import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from tcp_switch import TcpSwitch

from cambista.config import Config
from cambista.main import create_app

pytestmark = pytest.mark.anyio

FRONTEND = "https://frontend.example"
UNREACHABLE_URL = "postgresql://postgres:postgres@127.0.0.1:1/postgres"
RENDER_HEALTH_CHECK_LIMIT_SECONDS = 5


def config_for(database_url: str) -> Config:
    return Config(database_url=database_url, frontend_origin=FRONTEND, database_connect_timeout_seconds=1, health_timeout_seconds=1)


@asynccontextmanager
async def serving(config: Config, migrations: Path | None = None) -> AsyncGenerator[AsyncClient]:
    app = create_app(config) if migrations is None else create_app(config, migrations)

    async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def health(client: AsyncClient) -> tuple[int, str]:
    response = await client.get("/health")

    return response.status_code, response.text


async def test_health_is_ok_with_a_working_database(database_url: str) -> None:
    async with serving(config_for(database_url)) as client:
        assert await health(client) == (200, "OK")


async def test_the_server_starts_and_reports_503_without_a_database() -> None:
    async with serving(config_for(UNREACHABLE_URL)) as client:
        status, body = await health(client)

    assert status == 503
    assert "OK" not in body


@pytest.mark.parametrize("outage", [TcpSwitch.cut, TcpSwitch.silence])
async def test_health_reports_503_while_the_database_is_gone(database_switch: TcpSwitch, outage: Callable[[TcpSwitch], None]) -> None:
    async with serving(config_for(database_switch.url)) as client:
        assert await health(client) == (200, "OK")
        outage(database_switch)

        asked_at = time.monotonic()
        assert await health(client) == (503, "DOWN")
        assert time.monotonic() - asked_at < RENDER_HEALTH_CHECK_LIMIT_SECONDS

        database_switch.restore()
        assert await health(client) == (200, "OK")


async def test_migrations_run_once_a_database_missing_at_startup_is_back(database_url: str, database_switch: TcpSwitch, tmp_path: Path) -> None:
    (tmp_path / "0001_first.sql").write_text("CREATE TABLE first (id integer)", encoding="utf-8")
    database_switch.cut()

    async with serving(config_for(database_switch.url), tmp_path) as client:
        assert await health(client) == (503, "DOWN")
        database_switch.restore()
        assert await health(client) == (200, "OK")

    connection = await asyncpg.connect(database_url)

    try:
        assert await connection.fetchval("SELECT to_regclass('first')::text") == "first"
    finally:
        await connection.close()


async def test_only_the_frontend_may_read_answers_in_a_browser(database_url: str) -> None:
    async with serving(config_for(database_url)) as client:
        allowed = await client.get("/health", headers={"Origin": FRONTEND})
        refused = await client.get("/health", headers={"Origin": "https://elsewhere.example"})

    assert allowed.headers["access-control-allow-origin"] == FRONTEND
    assert "access-control-allow-origin" not in refused.headers


async def test_the_frontend_can_read_a_503_too() -> None:
    async with serving(config_for(UNREACHABLE_URL)) as client:
        response = await client.get("/health", headers={"Origin": FRONTEND})

    assert response.status_code == 503
    assert response.headers["access-control-allow-origin"] == FRONTEND
