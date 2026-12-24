from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import asyncpg
import pytest

from cambista.config import DEPOSIT_LIMITS
from cambista.db.database import MIGRATIONS_DIRECTORY
from cambista.db.deposits import read_deposits_to_confirm, read_unpaid_deposits
from cambista.db.migrator import apply_migrations
from cambista.db.payments import read_ledger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from asyncpg.pool import PoolConnectionProxy

pytestmark = pytest.mark.anyio

FLOODED = 4501
SAVED = 30_000
FLOOD = 3000
RETURNED = DEPOSIT_LIMITS.further_deposits
NOW = datetime(2026, 12, 23, 12, 4, tzinfo=UTC)
HISTORY = f"""
    INSERT INTO swaps (
        id, deposit_asset, payout_asset, rate_type, status, deposit_amount, payout_address, refund_address, deposit_index, deposit_address, expires_at
    )
    SELECT gen_random_uuid(), 'ETH', 'SOL', 'floating', 'completed', 1, 'payout', 'refund', number, 'deposit ' || number, now()
    FROM generate_series(1, 5000) AS number;

    INSERT INTO deposits (swap_id, tx_hash, amount, is_main, state, confirmations, detected_at)
    SELECT id, 'tx ' || number, 1, number = 0, 'confirmed', 6, now()
    FROM swaps, generate_series(0, CASE WHEN deposit_index < {FLOODED} THEN 5 ELSE {FLOOD - 1} END) AS number
    WHERE deposit_index <= {FLOODED} ORDER BY deposit_index, number;

    INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status)
    SELECT 'refund', swap_id, deposits.id, 'ETH', 'refund', 1, 'confirmed'
    FROM deposits JOIN swaps ON swaps.id = swap_id WHERE deposit_index < {FLOODED} OR is_main;
"""  # noqa: S608 - fixed numbers
QUEUE_THE_FLOOD = """
    INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status)
    SELECT 'refund', swap_id, deposits.id, 'ETH', 'refund', 1, 'queued'
    FROM deposits WHERE NOT EXISTS (SELECT FROM payments WHERE deposit_id = deposits.id) ORDER BY deposits.id
"""
READ_ROWS = """
    SELECT seq_tup_read + (SELECT sum(idx_tup_read)::bigint FROM pg_stat_user_indexes WHERE relname = 'deposits')
    FROM pg_stat_user_tables WHERE relname = 'deposits'
"""


async def rows_read(connection: PoolConnectionProxy) -> int:
    await connection.execute("SELECT pg_stat_force_next_flush()")

    return await connection.fetchval(READ_ROWS)


async def deposits_to_confirm(connection: PoolConnectionProxy) -> int:
    return len(await read_deposits_to_confirm(connection, "ETH", NOW, NOW - timedelta(hours=1), RETURNED))


async def unpaid_deposits(connection: PoolConnectionProxy) -> int:
    flooded = await connection.fetchval("SELECT id FROM swaps WHERE deposit_index = $1", FLOODED)

    return len(await read_unpaid_deposits(connection, flooded, RETURNED))


async def payments_ready_to_send(connection: PoolConnectionProxy) -> int:
    return len((await read_ledger(connection, "ETH", NOW, DEPOSIT_LIMITS)).ready)


@pytest.mark.parametrize(
    "query",
    [deposits_to_confirm, unpaid_deposits, payments_ready_to_send],
    ids=["to confirm", "unpaid", "ready to send"],
)
@pytest.mark.parametrize("statistics", ["ANALYZE", "SELECT"], ids=["with statistics", "without statistics"])
async def test_a_flood_in_a_long_history_is_not_counted_again_for_every_deposit(
    database_url: str, query: Callable[[PoolConnectionProxy], Awaitable[int]], statistics: str
) -> None:
    async with asyncpg.create_pool(database_url, min_size=1, max_size=1) as pool, pool.acquire() as connection:
        await apply_migrations(connection, MIGRATIONS_DIRECTORY)
        await connection.execute(HISTORY)
        await connection.execute(QUEUE_THE_FLOOD if query is payments_ready_to_send else "SELECT")
        await connection.execute(statistics)
        read_before = await rows_read(connection)

        assert await query(connection) == RETURNED
        assert await rows_read(connection) - read_before < 3 * SAVED
