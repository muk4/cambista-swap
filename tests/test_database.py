import asyncio
import time
from typing import TYPE_CHECKING

import asyncpg
import pytest

from cambista.config import Config
from cambista.db.database import Database

if TYPE_CHECKING:
    from tcp_switch import TcpSwitch

pytestmark = pytest.mark.anyio

SUPABASE_FREE_CONNECTIONS = 15


async def test_one_copy_never_holds_more_than_6_connections(database_url: str) -> None:
    database = Database(Config(database_url=database_url))
    await database.open()

    async def backend_id() -> int:
        async with database.connection() as connection:
            await connection.execute("SELECT pg_sleep(0.1)")

            return connection.get_server_pid()

    try:
        backends = await asyncio.gather(*(backend_id() for _ in range(SUPABASE_FREE_CONNECTIONS)))
    finally:
        await database.close()

    assert len(set(backends)) == 6


async def test_every_connection_keeps_its_timeouts(database_url: str) -> None:
    config = Config(
        database_url=database_url,
        database_max_connections=1,
        database_lock_timeout_seconds=2,
        database_statement_timeout_seconds=1,
        database_idle_in_transaction_timeout_seconds=3,
    )
    database = Database(config)
    await database.open()

    try:
        for _ in range(2):
            async with database.connection() as connection:
                assert await connection.fetchval("SHOW lock_timeout") == "2s"
                assert await connection.fetchval("SHOW statement_timeout") == "1s"
                assert await connection.fetchval("SHOW idle_in_transaction_session_timeout") == "3s"

        with pytest.raises(asyncpg.QueryCanceledError):
            async with database.connection() as connection:
                await connection.execute("SELECT pg_sleep(3)")
    finally:
        await database.close()


async def test_a_forgotten_transaction_ends_after_15_seconds_by_default(database_url: str) -> None:
    database = Database(Config(database_url=database_url))
    await database.open()

    try:
        async with database.connection() as connection:
            assert await connection.fetchval("SHOW idle_in_transaction_session_timeout") == "15s"
    finally:
        await database.close()


async def test_a_query_on_a_database_gone_silent_gives_up_after_the_command_timeout(database_switch: TcpSwitch) -> None:
    database = Database(Config(database_url=database_switch.url, database_command_timeout_seconds=1))
    await database.open()

    try:
        await database.ping()
        database_switch.silence()
        asked_at = time.monotonic()

        with pytest.raises(TimeoutError):
            async with asyncio.timeout(10):
                await database.ping()

        assert time.monotonic() - asked_at < 5
    finally:
        await database.close()
