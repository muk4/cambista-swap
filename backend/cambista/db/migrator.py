import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from asyncpg.pool import PoolConnectionProxy

MIGRATION_LOCK_KEY = 7_201_001


def _read_migrations(directory: Path) -> list[tuple[str, str]]:
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(directory.glob("*.sql"))]


async def apply_migrations(connection: PoolConnectionProxy, directory: Path) -> None:
    migrations = await asyncio.to_thread(_read_migrations, directory)

    async with connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock($1)", MIGRATION_LOCK_KEY)
        await connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = {str(record["name"]) for record in await connection.fetch("SELECT name FROM schema_migrations")}

        for name, sql in migrations:
            if name not in applied:
                await connection.execute(sql)
                await connection.execute("INSERT INTO schema_migrations (name) VALUES ($1)", name)
