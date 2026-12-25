from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from datetime import datetime, timedelta
    from uuid import UUID

    from asyncpg.pool import PoolConnectionProxy

READ_THROUGH = "(SELECT read_through FROM chain_state WHERE chain_state.asset = swaps.deposit_asset)"


def is_followed_to_the_end(longest_unread: str) -> str:
    return f"(swaps.unread_since IS NULL OR swaps.unread_at - swaps.unread_since >= {longest_unread})"


async def mark_unread(connection: PoolConnectionProxy, asked_at: Mapping[UUID, datetime], longest_break: timedelta) -> None:
    query = """
        UPDATE swaps
        SET unread_since = coalesce(unread_since + greatest(asked.at - unread_at - $3, interval '0'), asked.at), unread_at = asked.at
        FROM unnest($1::uuid[], $2::timestamptz[]) AS asked(id, at)
        WHERE swaps.id = asked.id AND (unread_at IS NULL OR unread_at < asked.at)
        """

    await connection.execute(query, list(asked_at.keys()), list(asked_at.values()), longest_break)


async def forget_unread(connection: PoolConnectionProxy, swap_ids: Collection[UUID], through: datetime) -> None:
    query = f"""
        UPDATE swaps SET unread_since = NULL, unread_at = NULL
        WHERE id = ANY($1) AND unread_since <= $2 AND {READ_THROUGH} <= $2
        """  # noqa: S608 - fixed parts of the query

    await connection.execute(query, list(swap_ids), through)


async def read_unread(connection: PoolConnectionProxy, swap_ids: Collection[UUID]) -> dict[UUID, timedelta]:
    query = "SELECT id, unread_at - unread_since AS lasted FROM swaps WHERE id = ANY($1) AND unread_since IS NOT NULL"

    return {record["id"]: record["lasted"] for record in await connection.fetch(query, list(swap_ids))}
