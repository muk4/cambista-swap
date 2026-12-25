from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import Cursor

READ_THROUGH = "(SELECT read_through FROM chain_state WHERE chain_state.asset = swaps.deposit_asset)"


async def lock_chain_state(connection: PoolConnectionProxy, asset: str) -> Cursor | None:
    return await connection.fetchval("SELECT watch_cursor FROM chain_state WHERE asset = $1 FOR UPDATE", asset)


async def lock_chain_states(connection: PoolConnectionProxy, assets: tuple[str, ...]) -> None:
    await connection.execute("SELECT 1 FROM chain_state WHERE asset = ANY($1) ORDER BY asset FOR UPDATE", assets)


async def save_cursor(connection: PoolConnectionProxy, asset: str, cursor: Cursor, read_through: datetime | None) -> None:
    query = "UPDATE chain_state SET watch_cursor = $2, read_through = greatest(read_through, $3) WHERE asset = $1"

    await connection.execute(query, asset, cursor, read_through)


async def note_silence(connection: PoolConnectionProxy, asset: str, at: datetime, down_before: datetime) -> bool:
    is_down = await connection.fetchval(
        """
        UPDATE chain_state
        SET silent_since = coalesce(silent_since, $2), down_since = CASE WHEN silent_since <= $3 THEN silent_since END
        WHERE asset = $1 AND down_since IS NULL
        RETURNING down_since IS NOT NULL
        """,
        asset,
        at,
        down_before,
    )

    return is_down is True


async def end_silence(connection: PoolConnectionProxy, asset: str) -> datetime | None:
    down_since = await connection.fetchval("SELECT down_since FROM chain_state WHERE asset = $1", asset)
    await connection.execute("UPDATE chain_state SET silent_since = NULL, down_since = NULL WHERE asset = $1 AND silent_since IS NOT NULL", asset)

    return down_since


async def read_down_networks(connection: PoolConnectionProxy) -> set[str]:
    records = await connection.fetch("SELECT asset FROM chain_state WHERE down_since IS NOT NULL")

    return {record["asset"] for record in records}
