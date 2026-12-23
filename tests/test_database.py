import asyncio

import asyncpg
import pytest

from cambista.config import Config
from cambista.db.database import Database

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


async def test_every_connection_keeps_the_lock_and_statement_timeouts(database_url: str) -> None:
    config = Config(database_url=database_url, database_max_connections=1, database_lock_timeout_seconds=2, database_statement_timeout_seconds=1)
    database = Database(config)
    await database.open()

    try:
        for _ in range(2):
            async with database.connection() as connection:
                assert await connection.fetchval("SHOW lock_timeout") == "2s"
                assert await connection.fetchval("SHOW statement_timeout") == "1s"

        with pytest.raises(asyncpg.QueryCanceledError):
            async with database.connection() as connection:
                await connection.execute("SELECT pg_sleep(3)")
    finally:
        await database.close()
