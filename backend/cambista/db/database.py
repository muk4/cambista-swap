import asyncio
import contextlib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import asyncpg

from cambista.db.migrator import apply_migrations

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from asyncpg.pool import PoolConnectionProxy

    from cambista.config import Config

MIGRATIONS_DIRECTORY = Path(__file__).parent / "migrations"
DATABASE_ERRORS = (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError)
TRY_AGAIN_LATER = (
    OSError,
    TimeoutError,
    asyncpg.InterfaceError,
    asyncpg.PostgresConnectionError,
    asyncpg.CannotConnectNowError,
    asyncpg.TooManyConnectionsError,
    asyncpg.InternalServerError,
    asyncpg.LockNotAvailableError,
    asyncpg.AdminShutdownError,
    asyncpg.CrashShutdownError,
    asyncpg.DeadlockDetectedError,
    asyncpg.SerializationError,
)


class UnreadableDatabaseAddressError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "DATABASE_URL cannot be read. It must look like postgresql://user:password@host:5432/database, "
            "with special characters in the password percent-encoded.",
        )


class Database:
    def __init__(self, config: Config, migrations: Path = MIGRATIONS_DIRECTORY) -> None:
        self._config = config
        self._migrations = migrations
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

    async def close(self) -> None:
        if self._pool is None:
            return

        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self._config.database_connect_timeout_seconds):
                await self._pool.close()

    async def migrate(self) -> None:
        async with self.connection() as connection:
            await apply_migrations(connection, self._migrations)

    async def ping(self) -> None:
        async with self.connection() as connection:
            await connection.execute("SELECT 1")

    @asynccontextmanager
    async def connection(self) -> AsyncGenerator[PoolConnectionProxy]:
        if self._pool is None:
            message = "The database is not open"
            raise RuntimeError(message)

        try:
            connection = await self._pool.acquire(timeout=self._config.database_connect_timeout_seconds)
        except ValueError:
            raise UnreadableDatabaseAddressError from None

        try:
            yield connection
        finally:
            await self._pool.release(connection)

    async def _limit_waiting(self, connection: asyncpg.Connection) -> None:
        limits = {
            "lock_timeout": self._config.database_lock_timeout_seconds,
            "statement_timeout": self._config.database_statement_timeout_seconds,
            "idle_in_transaction_session_timeout": self._config.database_idle_in_transaction_timeout_seconds,
        }
        await connection.execute(
            "SELECT set_config(name, setting, false) FROM unnest($1::text[], $2::text[]) AS limits (name, setting)",
            list(limits),
            [f"{round(seconds * 1000)}ms" for seconds in limits.values()],
        )

    async def _keep_session_settings(self, _connection: asyncpg.Connection) -> None:
        return
