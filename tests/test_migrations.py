import asyncio
from pathlib import Path

import asyncpg
import pytest

from cambista.config import Config
from cambista.db.database import Database

pytestmark = pytest.mark.anyio


def write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


async def start_copy(config: Config, migrations: Path) -> None:
    database = Database(config, migrations)

    try:
        await database.open()
    finally:
        await database.close()


async def rows(database_url: str, query: str) -> list[object]:
    connection = await asyncpg.connect(database_url)

    try:
        return [record[0] for record in await connection.fetch(query)]
    finally:
        await connection.close()


async def test_migrations_run_once_in_the_order_of_their_names(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0002_add_row.sql", "INSERT INTO log VALUES ('second')")
    write(tmp_path, "0001_create_log.sql", "CREATE TABLE log (entry text); INSERT INTO log VALUES ('first')")

    await start_copy(Config(database_url=database_url), tmp_path)
    await start_copy(Config(database_url=database_url), tmp_path)

    assert await rows(database_url, "SELECT entry FROM log") == ["first", "second"]


async def test_two_copies_starting_at_once_apply_a_migration_once(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0001_create_log.sql", "CREATE TABLE log (entry text); INSERT INTO log VALUES ('once'); SELECT pg_sleep(0.3)")
    config = Config(database_url=database_url)

    await asyncio.gather(start_copy(config, tmp_path), start_copy(config, tmp_path))

    assert await rows(database_url, "SELECT entry FROM log") == ["once"]


async def test_a_failing_migration_leaves_the_schema_as_it_was(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0001_create_log.sql", "CREATE TABLE log (entry text)")
    write(tmp_path, "0002_broken.sql", "ALTER TABLE missing ADD COLUMN entry text")

    with pytest.raises(asyncpg.UndefinedTableError):
        await start_copy(Config(database_url=database_url), tmp_path)

    assert await rows(database_url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'") == []


async def test_an_old_copy_starts_on_a_schema_from_a_newer_one(database_url: str, tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    write(old, "0001_create_log.sql", "CREATE TABLE log (entry text)")
    write(new, "0001_create_log.sql", "CREATE TABLE log (entry text)")
    write(new, "0002_add_column.sql", "ALTER TABLE log ADD COLUMN detail text")
    config = Config(database_url=database_url)

    await start_copy(config, new)
    await start_copy(config, old)

    assert await rows(database_url, "SELECT name FROM schema_migrations ORDER BY name") == ["0001_create_log.sql", "0002_add_column.sql"]


async def test_a_migration_gives_up_on_a_table_the_old_copy_holds_locked(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0001_add_column.sql", "ALTER TABLE busy ADD COLUMN detail text")
    old_copy = await asyncpg.connect(database_url)

    try:
        await old_copy.execute("CREATE TABLE busy (id integer)")

        async with old_copy.transaction():
            await old_copy.execute("SELECT * FROM busy")

            with pytest.raises(asyncpg.LockNotAvailableError):
                await start_copy(Config(database_url=database_url, database_lock_timeout_seconds=0.5), tmp_path)
    finally:
        await old_copy.close()
