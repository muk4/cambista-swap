import asyncio
import time
from shutil import copytree
from typing import TYPE_CHECKING, override

import pytest
from database_session import first_column
from serving import health, serving, wait_until_healthy

from cambista.config import Config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.main import utc_now
from cambista.services.health import Health, Monitored
from cambista.services.health_journal import HealthJournal
from cambista.services.loop_watch import LoopWatch
from cambista.services.migrations import Migrations
from cambista.services.wallets import Wallets

if TYPE_CHECKING:
    from pathlib import Path

    from httpx import AsyncClient
    from tcp_switch import TcpSwitch

pytestmark = pytest.mark.anyio

FRONTEND = "https://frontend.example"
UNREACHABLE_URL = "postgresql://postgres:postgres@127.0.0.1:1/postgres"
RENDER_HEALTH_CHECK_LIMIT_SECONDS = 5
WELL_UNDER_THE_LIMIT_SECONDS = 3.5


def config_for(database_url: str) -> Config:
    return Config(
        database_url=database_url,
        frontend_origin=FRONTEND,
        database_connect_timeout_seconds=1,
        health_timeout_seconds=1,
        migration_startup_wait_seconds=2,
        migration_retry_seconds=0.1,
    )


async def timed_health(client: AsyncClient) -> tuple[int, float]:
    asked_at = time.monotonic()
    status, _ = await health(client)

    return status, time.monotonic() - asked_at


async def test_health_is_ok_with_a_working_database(database_url: str) -> None:
    async with serving(config_for(database_url)) as client:
        assert await health(client) == (200, "OK")


async def test_the_server_starts_and_reports_503_without_a_database() -> None:
    async with serving(config_for(UNREACHABLE_URL)) as client:
        status, body = await health(client)

    assert status == 503
    assert "OK" not in body


@pytest.mark.parametrize("outage", ["cut", "silence"])
async def test_health_reports_503_while_the_database_is_gone(database_switch: TcpSwitch, outage: str) -> None:
    async with serving(config_for(database_switch.url)) as client:
        assert await health(client) == (200, "OK")
        getattr(database_switch, outage)()

        status, seconds = await timed_health(client)
        assert status == 503
        assert seconds < RENDER_HEALTH_CHECK_LIMIT_SECONDS

        database_switch.restore()
        await wait_until_healthy(client)


@pytest.mark.parametrize("visitors", [1, 6, 20])
async def test_with_the_default_limits_a_silent_database_is_reported_well_in_time(database_switch: TcpSwitch, visitors: int) -> None:
    async with serving(Config(database_url=database_switch.url)) as client:
        database_switch.silence()

        answers = await asyncio.gather(*(timed_health(client) for _ in range(visitors)))

    assert {status for status, _ in answers} == {503}
    assert max(seconds for _, seconds in answers) < WELL_UNDER_THE_LIMIT_SECONDS


async def test_migrations_run_once_a_database_missing_at_startup_is_back(database_url: str, database_switch: TcpSwitch, tmp_path: Path) -> None:
    copytree(MIGRATIONS_DIRECTORY, tmp_path, dirs_exist_ok=True)
    (tmp_path / "0001_first.sql").write_text("CREATE TABLE first (id integer)", encoding="utf-8")
    database_switch.cut()

    async with serving(config_for(database_switch.url), tmp_path) as client:
        assert await health(client) == (503, "DOWN")
        database_switch.restore()
        await wait_until_healthy(client)

    assert await first_column(database_url, "SELECT to_regclass('first')::text") == ["first"]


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


class HangingDatabase(Database):
    def __init__(self) -> None:
        super().__init__(Config(database_url=UNREACHABLE_URL))
        self.ping_was_cancelled = asyncio.Event()

    @override
    async def migrate(self) -> None:
        pass

    @override
    async def ping(self) -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            self.ping_was_cancelled.set()
            raise


async def test_health_gives_up_the_question_it_no_longer_waits_for() -> None:
    database = HangingDatabase()
    migrations = Migrations(database, 1, lambda: None)
    await migrations.start(1)

    config = Config(database_url=UNREACHABLE_URL, health_timeout_seconds=0.1)
    wallets = Wallets(config, {}, utc_now)
    journal = HealthJournal(database, config, utc_now)
    health_of_a_hanging_database = Health(
        database, migrations, config, Monitored(wallets, journal, LoopWatch(journal, 1), utc_now, lambda _asset: True)
    )

    assert not (await health_of_a_hanging_database.report()).is_database_up

    async with asyncio.timeout(1):
        await database.ping_was_cancelled.wait()
