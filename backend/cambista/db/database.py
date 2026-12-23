import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from asyncpg.pool import PoolConnectionProxy

from cambista.config import Config
from cambista.db.migrator import apply_migrations

MIGRATIONS_DIRECTORY = Path(__file__).parent / "migrations"
UNREACHABLE = (OSError, TimeoutError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError)
DATABASE_ERRORS = (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError)

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, config: Config, migrations: Path = MIGRATIONS_DIRECTORY) -> None:
        self._config = config
        self._migrations = migrations
        self._migration_lock = asyncio.Lock()
        self._is_migrated = False
        self._pool: asyncpg.Pool | None = None

    async def open(self) -> None:
        self._pool = await asyncpg.create_pool(
            self._config.database_url,
            min_size=0,
            max_size=self._config.database_max_connections,
            timeout=self._config.database_connect_timeout_seconds,
            command_timeout=self._config.database_command_timeout_seconds,
            init=self._limit_waiting,
            reset=self._keep_session_settings,
        )

        try:
            await self.migrate()
        except UNREACHABLE as error:
            logger.warning("The database cannot be reached, so migrations will run later: %r", error)

    async def close(self) -> None:
        if self._pool is None:
            return

        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self._config.database_connect_timeout_seconds):
                await self._pool.close()

    async def migrate(self) -> None:
        async with self._migration_lock:
            if self._is_migrated:
                return

            async with self.connection() as connection:
                await apply_migrations(connection, self._migrations)

            self._is_migrated = True

    async def ping(self) -> None:
        async with self.connection() as connection:
            await connection.execute("SELECT 1")

    @asynccontextmanager
    async def connection(self) -> AsyncGenerator[PoolConnectionProxy]:
        if self._pool is None:
            message = "The database is not open"
            raise RuntimeError(message)

        async with self._pool.acquire(timeout=self._config.database_connect_timeout_seconds) as connection:
            yield connection

    async def _limit_waiting(self, connection: asyncpg.Connection) -> None:
        await connection.execute(
            "SELECT set_config('lock_timeout', $1, false), set_config('statement_timeout', $2, false)",
            f"{round(self._config.database_lock_timeout_seconds * 1000)}ms",
            f"{round(self._config.database_statement_timeout_seconds * 1000)}ms",
        )

    async def _keep_session_settings(self, _connection: asyncpg.Connection) -> None:
        return
