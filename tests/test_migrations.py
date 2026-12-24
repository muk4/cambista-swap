import asyncio
import shutil
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import first_column, session
from stage import wait_until_blocked

from cambista.config import Config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio


SWAP_AND_ITS_EVENTS = """
    INSERT INTO swaps (id, deposit_asset, payout_asset, rate_type, status, deposit_amount, payout_address, refund_address,
        deposit_index, deposit_address, expires_at)
    VALUES ('8f14e45f-ceea-467a-9b36-2a1b1c9d0e11', 'ETH', 'SOL', 'floating', 'completed', 0.01, 'to', 'back', 1, 'deposit', '2026-12-01 12:00Z');
    INSERT INTO events (swap_id, type, data, created_at)
    VALUES ('8f14e45f-ceea-467a-9b36-2a1b1c9d0e11', 'swap_created', '{}', '2026-12-01 10:00Z'),
        ('8f14e45f-ceea-467a-9b36-2a1b1c9d0e11', 'swap_completed', '{}', '2026-12-01 10:05Z');
"""

EXPIRY = "0006_expiry_and_further_refunds.sql"
FAILED_PAYMENTS = "0007_failed_payments.sql"
ADDED_COLUMNS = """
    SELECT table_name || '.' || column_name FROM information_schema.columns
    WHERE (table_name, column_name)
        IN (('chain_state', 'watch_cursor'), ('payment_txs', 'answered_at'), ('payments', 'attempts'), ('swaps', 'watch_until'))
    ORDER BY 1
"""


def write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


async def migrate_once(config: Config, migrations: Path) -> None:
    database = Database(config, migrations)
    await database.open()

    try:
        await database.migrate()
    finally:
        await database.close()


async def test_migrations_run_once_in_the_order_of_their_names(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0002_add_row.sql", "INSERT INTO log VALUES ('second')")
    write(tmp_path, "0001_create_log.sql", "CREATE TABLE log (entry text); INSERT INTO log VALUES ('first')")

    await migrate_once(Config(database_url=database_url), tmp_path)
    await migrate_once(Config(database_url=database_url), tmp_path)

    assert await first_column(database_url, "SELECT entry FROM log") == ["first", "second"]


async def test_two_copies_starting_at_once_apply_a_migration_once(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0001_create_log.sql", "CREATE TABLE log (entry text); INSERT INTO log VALUES ('once'); SELECT pg_sleep(0.3)")
    config = Config(database_url=database_url)

    await asyncio.gather(migrate_once(config, tmp_path), migrate_once(config, tmp_path))

    assert await first_column(database_url, "SELECT entry FROM log") == ["once"]


async def test_a_failing_migration_leaves_the_schema_as_it_was(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0001_create_log.sql", "CREATE TABLE log (entry text)")
    write(tmp_path, "0002_broken.sql", "ALTER TABLE missing ADD COLUMN entry text")

    with pytest.raises(asyncpg.UndefinedTableError):
        await migrate_once(Config(database_url=database_url), tmp_path)

    assert await first_column(database_url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'") == []


async def test_the_new_cursor_starts_where_the_old_copy_had_read_to(database_url: str, tmp_path: Path) -> None:
    for migration in sorted(MIGRATIONS_DIRECTORY.glob("*.sql"))[:4]:
        shutil.copy(migration, tmp_path)

    config = Config(database_url=database_url)
    await migrate_once(config, tmp_path)
    old_copy = await asyncpg.connect(database_url)

    try:
        await old_copy.execute("UPDATE chain_state SET cursor = 'read-to-here' WHERE asset = 'ETH'")
    finally:
        await old_copy.close()

    await migrate_once(config, MIGRATIONS_DIRECTORY)

    assert await first_column(database_url, "SELECT watch_cursor FROM chain_state ORDER BY asset") == [None, "read-to-here", None]


async def test_the_migration_does_not_deadlock_with_an_older_copy_creating_a_swap(database_url: str, tmp_path: Path) -> None:
    for migration in sorted(MIGRATIONS_DIRECTORY.glob("*.sql"))[:5]:
        shutil.copy(migration, tmp_path)

    config = Config(database_url=database_url)
    await migrate_once(config, tmp_path)

    async with session(database_url) as older_copy:
        async with older_copy.transaction():
            await older_copy.execute("SELECT 1 FROM chain_state WHERE asset = ANY('{ETH,SOL}') ORDER BY asset FOR UPDATE")
            migrating = asyncio.create_task(migrate_once(config, MIGRATIONS_DIRECTORY))
            await wait_until_blocked(older_copy, migrating)
            await older_copy.execute(SWAP_AND_ITS_EVENTS)

        await migrating

    assert await first_column(database_url, "SELECT count(*) FROM schema_migrations") == [len(list(MIGRATIONS_DIRECTORY.glob("*.sql")))]


@pytest.mark.parametrize("landed_first", [(EXPIRY,), (FAILED_PAYMENTS,)], ids=["expiry first", "failed payments first"])
async def test_expiry_and_failed_payments_apply_in_either_order(database_url: str, tmp_path: Path, landed_first: tuple[str, ...]) -> None:
    for migration in MIGRATIONS_DIRECTORY.glob("*.sql"):
        if migration.name < EXPIRY or migration.name in landed_first:
            shutil.copy(migration, tmp_path)

    config = Config(database_url=database_url)
    await migrate_once(config, tmp_path)

    async with session(database_url) as older_copy:
        await older_copy.execute(SWAP_AND_ITS_EVENTS)

    await migrate_once(config, MIGRATIONS_DIRECTORY)

    names = sorted(migration.name for migration in MIGRATIONS_DIRECTORY.glob("*.sql"))
    assert await first_column(database_url, "SELECT name FROM schema_migrations ORDER BY name") == names
    assert await first_column(database_url, ADDED_COLUMNS) == [
        "chain_state.watch_cursor",
        "payment_txs.answered_at",
        "payments.attempts",
        "swaps.watch_until",
    ]


async def test_an_old_copy_starts_on_a_schema_from_a_newer_one(database_url: str, tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    write(old, "0001_create_log.sql", "CREATE TABLE log (entry text)")
    write(new, "0001_create_log.sql", "CREATE TABLE log (entry text)")
    write(new, "0002_add_column.sql", "ALTER TABLE log ADD COLUMN detail text")
    config = Config(database_url=database_url)

    await migrate_once(config, new)
    await migrate_once(config, old)

    assert await first_column(database_url, "SELECT name FROM schema_migrations ORDER BY name") == ["0001_create_log.sql", "0002_add_column.sql"]


async def test_swaps_from_before_the_reservations_keep_the_time_they_were_created(database_url: str, tmp_path: Path) -> None:
    config = Config(database_url=database_url)

    for name in ("0001_prices.sql", "0002_swaps.sql", "0003_deposits_and_payments.sql"):
        write(tmp_path, name, (MIGRATIONS_DIRECTORY / name).read_text(encoding="utf-8"))

    await migrate_once(config, tmp_path)

    async with session(database_url) as older_copy:
        await older_copy.execute(SWAP_AND_ITS_EVENTS)

    await migrate_once(config, MIGRATIONS_DIRECTORY)

    created = "SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') FROM swaps"
    assert await first_column(database_url, created) == ["2026-12-01 10:00"]


async def test_a_migration_gives_up_on_a_table_the_old_copy_holds_locked(database_url: str, tmp_path: Path) -> None:
    write(tmp_path, "0001_add_column.sql", "ALTER TABLE busy ADD COLUMN detail text")
    old_copy = await asyncpg.connect(database_url)

    try:
        await old_copy.execute("CREATE TABLE busy (id integer)")

        async with old_copy.transaction():
            await old_copy.execute("SELECT * FROM busy")

            with pytest.raises(asyncpg.LockNotAvailableError):
                await migrate_once(Config(database_url=database_url, database_lock_timeout_seconds=0.5), tmp_path)
    finally:
        await old_copy.close()
