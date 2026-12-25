import asyncio
import contextlib
import logging
import os
import socket
import sys
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from itertools import count
from pathlib import Path
from shutil import copytree
from typing import TYPE_CHECKING, override
from urllib.parse import urlsplit

import asyncpg
import pytest
from database_session import first_column, session
from httpx import AsyncClient, TransportError
from serving import PATIENCE_SECONDS, eventually, health, serving, wait_until_healthy

import cambista
from cambista.config import Config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.db.migrator import MIGRATION_LOCK_KEY
from cambista.services.migrations import Migrations

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from tcp_switch import TcpSwitch

pytestmark = pytest.mark.anyio

AT_ONCE_SECONDS = 5
LONG_SECONDS = 60
WORKER = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
PORTS_NO_OUTGOING_CONNECTION_GETS = count(20_000 + 1_000 * WORKER + os.getpid() % 900)
PASSWORD = "Sup3rS3cret"  # noqa: S105 - made up for this test, opens nothing
SLOW_MIGRATION = "SELECT pg_sleep(2); CREATE TABLE made (id integer)"
SERVER = """
import sys
from pathlib import Path

import uvicorn
from cambista.bot_check.memory import MemoryBotCheck
from cambista.config import Config
from cambista.main import Outside, create_app
from cambista.prices.memory import MemoryPrices

config = Config(
    database_url=sys.argv[1],
    database_lock_timeout_seconds=0.2,
    migration_startup_wait_seconds=0.2,
    migration_retry_seconds=0.1,
)
outside = Outside(MemoryPrices({}), MemoryBotCheck(""))
uvicorn.run(create_app(config, outside, Path(sys.argv[2])), host="127.0.0.1", port=int(sys.argv[3]))
"""


def quick_config(database_url: str) -> Config:
    return Config(
        database_url=database_url,
        database_connect_timeout_seconds=1,
        database_lock_timeout_seconds=0.3,
        health_timeout_seconds=1,
        migration_startup_wait_seconds=0.3,
        migration_retry_seconds=0.1,
    )


def slow_to_give_up_config(database_url: str) -> Config:
    return replace(quick_config(database_url), database_connect_timeout_seconds=LONG_SECONDS, health_timeout_seconds=LONG_SECONDS)


def write(directory: Path, sql: str) -> None:
    copytree(MIGRATIONS_DIRECTORY, directory, dirs_exist_ok=True)
    (directory / "0001_change.sql").write_text(sql, encoding="utf-8")


def names(directory: Path) -> list[str]:
    return sorted(file.name for file in directory.iterdir())


async def assert_503_at_once(client: AsyncClient) -> None:
    asked_at = time.monotonic()
    answers = await asyncio.gather(*(health(client) for _ in range(6)))

    assert answers == [(503, "DOWN")] * 6
    assert time.monotonic() - asked_at < AT_ONCE_SECONDS


async def test_health_does_not_wait_for_a_migration_that_is_still_running(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, SLOW_MIGRATION)

    async with serving(slow_to_give_up_config(database_url), tmp_path) as client:
        await assert_503_at_once(client)
        await wait_until_healthy(client)

    assert await first_column(database_url, "SELECT to_regclass('made')::text") == ["made"]


async def test_health_does_not_wait_for_another_copy_holding_the_migration_lock(database_url: str) -> None:
    async with session(database_url) as other_copy:
        await other_copy.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)

        async with serving(slow_to_give_up_config(database_url)) as client:
            await assert_503_at_once(client)
            await other_copy.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)
            await wait_until_healthy(client)


async def test_health_does_not_wait_when_the_database_goes_silent_during_a_migration(database_switch: TcpSwitch, tmp_path: Path) -> None:
    write(tmp_path, SLOW_MIGRATION)

    async with serving(slow_to_give_up_config(database_switch.url), tmp_path) as client:
        database_switch.silence()
        await assert_503_at_once(client)
        database_switch.cut()


async def test_a_silent_database_does_not_hold_up_the_start(database_switch: TcpSwitch) -> None:
    database_switch.silence()
    started_at = time.monotonic()

    config = Config(database_url=database_switch.url, database_connect_timeout_seconds=LONG_SECONDS, migration_startup_wait_seconds=0.3)

    async with serving(config) as client:
        assert time.monotonic() - started_at < AT_ONCE_SECONDS
        await assert_503_at_once(client)


async def test_the_start_does_not_sit_out_its_wait_once_the_first_attempt_has_failed(database_url: str) -> None:
    config = Config(database_url=database_url, database_lock_timeout_seconds=0.3, migration_startup_wait_seconds=LONG_SECONDS)

    async with session(database_url) as other_copy:
        await other_copy.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)
        started_at = time.monotonic()

        async with serving(config) as client:
            assert time.monotonic() - started_at < PATIENCE_SECONDS
            assert await health(client) == (503, "DOWN")


async def test_a_lock_on_a_table_delays_the_migration_instead_of_stopping_the_server(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "ALTER TABLE busy ADD COLUMN detail text")

    async with session(database_url) as old_copy:
        await old_copy.execute("CREATE TABLE busy (id integer)")
        await old_copy.execute("BEGIN; LOCK TABLE busy")

        async with serving(quick_config(database_url), tmp_path) as client:
            await asyncio.sleep(1)
            assert await health(client) == (503, "DOWN")
            await old_copy.execute("COMMIT")
            await wait_until_healthy(client)


async def test_a_database_out_of_connections_delays_the_migration(database_url: str) -> None:
    role = f"limited_{uuid.uuid4().hex}"
    address = urlsplit(database_url)
    limited_url = address._replace(netloc=f"{role}:{role}@{address.hostname}:{address.port}").geturl()

    async with session(database_url) as owner:
        await owner.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{role}' CONNECTION LIMIT 1")
        await owner.execute(f"GRANT CREATE ON SCHEMA public TO {role}")

    async with session(limited_url) as taken:
        with pytest.raises(asyncpg.TooManyConnectionsError):
            await asyncpg.connect(limited_url)

        async with serving(quick_config(limited_url)) as client:
            assert await health(client) == (503, "DOWN")
            await taken.close()
            await wait_until_healthy(client)


async def test_an_operator_ending_the_connection_delays_the_migration(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, SLOW_MIGRATION)
    end_the_migration = """
        SELECT pg_terminate_backend(pid) FROM pg_stat_activity
        WHERE datname = current_database() AND query LIKE 'SELECT pg_sleep%'
    """

    async with serving(quick_config(database_url), tmp_path) as client:
        async with session(database_url) as operator:
            await eventually(lambda: operator.fetchval(end_the_migration))

        await wait_until_healthy(client)


@pytest.mark.parametrize("sqlstate", ["XX000", "53300", "55P03", "57P01", "57P02", "57P03", "40P01", "40001"])
async def test_a_passing_database_error_delays_the_migration_instead_of_stopping_the_server(database_url: str, tmp_path: Path, sqlstate: str) -> None:
    write(
        tmp_path,
        f"""
        DO $$ BEGIN
            IF nextval('attempts') = 1 THEN
                RAISE EXCEPTION USING ERRCODE = '{sqlstate}';
            END IF;
        END $$;
        """,
    )

    async with session(database_url) as owner:
        await owner.execute("CREATE SEQUENCE attempts")

    async with serving(quick_config(database_url), tmp_path) as client:
        await wait_until_healthy(client)

    assert await first_column(database_url, 'SELECT name FROM schema_migrations ORDER BY name COLLATE "C"') == names(tmp_path)


async def test_two_copies_start_while_a_migration_outlasts_the_lock_timeout(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "CREATE TABLE log (entry text); INSERT INTO log VALUES ('once'); SELECT pg_sleep(1.5)")
    config = quick_config(database_url)

    async with serving(config, tmp_path) as first, serving(config, tmp_path) as second:
        await asyncio.gather(wait_until_healthy(first), wait_until_healthy(second))

    assert await first_column(database_url, "SELECT entry FROM log") == ["once"]


async def test_a_broken_migration_stops_the_start(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "ALTER TABLE missing ADD COLUMN detail text")

    with pytest.raises(asyncpg.UndefinedTableError):
        async with serving(quick_config(database_url), tmp_path):
            pytest.fail("The server started with a broken migration")


def free_port() -> int:
    while True:
        port = next(PORTS_NO_OUTGOING_CONNECTION_GETS)

        with contextlib.suppress(OSError), socket.socket() as probe:
            probe.bind(("127.0.0.1", port))

            return port


@asynccontextmanager
async def server_process(database_url: str, migrations: Path, port: int) -> AsyncGenerator[asyncio.subprocess.Process]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        SERVER,
        database_url,
        str(migrations),
        str(port),
        env={**os.environ, "PYTHONPATH": str(Path(cambista.__path__[0]).parent)},
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def wait_until_it_answers(port: int) -> int:
    async with asyncio.timeout(PATIENCE_SECONDS), AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
        while True:
            try:
                return (await client.get("/health")).status_code
            except TransportError:
                await asyncio.sleep(0.1)


async def test_a_broken_migration_found_after_the_start_stops_the_process(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "ALTER TABLE missing ADD COLUMN detail text")
    port = free_port()

    async with session(database_url) as other_copy:
        await other_copy.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)

        async with server_process(database_url, tmp_path, port) as process:
            assert await wait_until_it_answers(port) == 503
            await other_copy.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)

            async with asyncio.timeout(PATIENCE_SECONDS):
                _, log = await process.communicate()

    assert process.returncode != 0
    assert "UndefinedTableError" in log.decode()


@pytest.mark.parametrize(
    "database_url",
    [
        f"postgres//user:{PASSWORD}@db.example:5432/postgres",
        f"https://user:{PASSWORD}@db.example/postgres",
        "db.example:5432",
        f'"postgresql://user:{PASSWORD}@db.example:5432/postgres"',
        f"postgresql://user:{PASSWORD}@db.example:5432/postgres?sslmode=requre",
        f"postgresql://user:{PASSWORD}#end@db.example:5432/postgres",
        f"postgresql://user:{PASSWORD}/end@db.example:5432/postgres",
        f"postgresql://user:{PASSWORD}@db.example:port/postgres",
    ],
)
async def test_a_mistyped_database_address_fails_the_start_without_printing_the_password(database_url: str, tmp_path: Path) -> None:
    async with server_process(database_url, tmp_path, free_port()) as process:
        async with asyncio.timeout(PATIENCE_SECONDS):
            _, log = await process.communicate()

    assert process.returncode != 0
    assert "DATABASE_URL" in log.decode()
    assert PASSWORD not in log.decode()


async def test_a_shutdown_ends_the_migration_when_the_database_has_gone_silent(
    database_url: str,
    database_switch: TcpSwitch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    write(tmp_path, SLOW_MIGRATION)
    config = replace(quick_config(database_switch.url), database_command_timeout_seconds=1)
    sleeping = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND query LIKE 'SELECT pg_sleep%'"

    async with serving(config, tmp_path):
        async with asyncio.timeout(PATIENCE_SECONDS), session(database_url) as operator:
            while True:
                if await operator.fetchval(sleeping):
                    break

                await asyncio.sleep(0.05)

        database_switch.silence()

    await asyncio.sleep(3)
    caplog.clear()

    with caplog.at_level(logging.WARNING):
        await asyncio.sleep(1)

    assert caplog.messages == []


class UnreachableDatabase(Database):
    def __init__(self) -> None:
        super().__init__(Config(database_url="postgresql://unused"))
        self.attempts = 0

    @override
    async def migrate(self) -> None:
        self.attempts += 1
        raise ConnectionRefusedError


async def test_a_stop_ends_the_attempts_to_migrate() -> None:
    database = UnreachableDatabase()
    migrations = Migrations(database, 0.05, lambda: pytest.fail("A database that is away must not stop the server"))
    await migrations.start(0.2)
    await migrations.stop(1)
    attempts = database.attempts

    await asyncio.sleep(0.3)

    assert database.attempts == attempts > 0
