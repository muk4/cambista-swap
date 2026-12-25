from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from uuid import UUID

    from asyncpg.pool import PoolConnectionProxy

READ_THROUGH = "(SELECT read_through FROM chain_state WHERE chain_state.asset = swaps.deposit_asset)"


def is_followed_to_the_end(longest_unread: str) -> str:
    return f"(swaps.unread_since IS NULL OR swaps.unread_since + {longest_unread} < {READ_THROUGH})"


async def mark_unread(connection: PoolConnectionProxy, swap_ids: Collection[UUID], at: datetime) -> list[UUID]:
    query = "UPDATE swaps SET unread_since = $2 WHERE id = ANY($1) AND unread_since IS NULL RETURNING id"

    return [record["id"] for record in await connection.fetch(query, list(swap_ids), at)]


async def forget_unread(connection: PoolConnectionProxy, swap_ids: Collection[UUID], through: datetime) -> None:
    query = f"UPDATE swaps SET unread_since = NULL WHERE id = ANY($1) AND unread_since IS NOT NULL AND {READ_THROUGH} <= $2"  # noqa: S608 - fixed parts of the query

    await connection.execute(query, list(swap_ids), through)


async def read_unread(connection: PoolConnectionProxy, swap_ids: Collection[UUID]) -> dict[UUID, datetime]:
    query = "SELECT id, unread_since FROM swaps WHERE id = ANY($1) AND unread_since IS NOT NULL"

    return {record["id"]: record["unread_since"] for record in await connection.fetch(query, list(swap_ids))}
