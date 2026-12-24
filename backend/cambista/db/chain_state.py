from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import Cursor


async def read_cursor(connection: PoolConnectionProxy, asset: str) -> Cursor | None:
    return await connection.fetchval("SELECT cursor FROM chain_state WHERE asset = $1", asset)


async def lock_chain_state(connection: PoolConnectionProxy, asset: str) -> Cursor | None:
    return await connection.fetchval("SELECT cursor FROM chain_state WHERE asset = $1 FOR UPDATE", asset)


async def lock_chain_states(connection: PoolConnectionProxy, assets: tuple[str, ...]) -> None:
    await connection.execute("SELECT 1 FROM chain_state WHERE asset = ANY($1) ORDER BY asset FOR UPDATE", assets)


async def save_cursor(connection: PoolConnectionProxy, asset: str, cursor: Cursor) -> None:
    await connection.execute("UPDATE chain_state SET cursor = $2 WHERE asset = $1", asset, cursor)
