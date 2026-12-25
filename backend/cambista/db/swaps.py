from dataclasses import astuple, fields
from typing import TYPE_CHECKING

from cambista.db.chain_state import READ_THROUGH
from cambista.db.unread_addresses import is_followed_to_the_end
from cambista.domain.fees import RateType
from cambista.domain.swap import ACTIVE_STATUSES, Swap, SwapReason, SwapStatus

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from decimal import Decimal
    from uuid import UUID

    from asyncpg import Record
    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.deposit_limits import DepositLimits

STATUSES_WATCHED_FOR_A_WHILE = [SwapStatus.COMPLETED, SwapStatus.EXPIRED, SwapStatus.REFUNDED]
COLUMNS = ", ".join(column.name for column in fields(Swap))
PLACEHOLDERS = ", ".join(f"${number}" for number in range(3, len(fields(Swap)) + 3))


async def read_unused_deposit_index(connection: PoolConnectionProxy) -> int:
    return await connection.fetchval("SELECT last_value + 1 FROM deposit_indexes")


async def next_deposit_index(connection: PoolConnectionProxy) -> int:
    return await connection.fetchval("SELECT nextval('deposit_indexes')")


async def insert_swap(connection: PoolConnectionProxy, swap: Swap, reserved_amount: Decimal, created_at: datetime) -> None:
    query = f"INSERT INTO swaps (reserved_amount, created_at, {COLUMNS}) VALUES ($1, $2, {PLACEHOLDERS})"  # noqa: S608 - column names from the class
    await connection.execute(query, reserved_amount, created_at, *astuple(swap))


def _swap(record: Record) -> Swap:
    return Swap(
        id=record["id"],
        deposit_asset=record["deposit_asset"],
        payout_asset=record["payout_asset"],
        rate_type=RateType(record["rate_type"]),
        status=SwapStatus(record["status"]),
        deposit_amount=record["deposit_amount"],
        payout_amount=record["payout_amount"],
        rate=record["rate"],
        fee=record["fee"],
        payout_address=record["payout_address"],
        refund_address=record["refund_address"],
        deposit_index=record["deposit_index"],
        deposit_address=record["deposit_address"],
        expires_at=record["expires_at"],
        reason=None if record["reason"] is None else SwapReason(record["reason"]),
        watch_until=record["watch_until"],
        is_deposit_limit_reached=record["is_deposit_limit_reached"],
        is_example=record["is_example"],
    )


async def read_swap(connection: PoolConnectionProxy, swap_id: UUID) -> Swap | None:
    record = await connection.fetchrow(f"SELECT {COLUMNS} FROM swaps WHERE id = $1", swap_id)  # noqa: S608 - column names from the class

    return None if record is None else _swap(record)


async def lock_swap(connection: PoolConnectionProxy, swap_id: UUID) -> Swap:
    records = await connection.fetch(f"SELECT {COLUMNS} FROM swaps WHERE id = $1 FOR UPDATE", swap_id)  # noqa: S608 - column names from the class

    return _swap(records[0])


async def read_swap_status(connection: PoolConnectionProxy, swap_id: UUID) -> str | None:
    return await connection.fetchval("SELECT status FROM swaps WHERE id = $1", swap_id)


async def save_progress(connection: PoolConnectionProxy, swap: Swap) -> None:
    await connection.execute(
        """
        UPDATE swaps SET status = $2, payout_amount = $3, rate = $4, reason = $5, watch_until = $6, is_deposit_limit_reached = $7 WHERE id = $1
        """,
        swap.id,
        swap.status,
        swap.payout_amount,
        swap.rate,
        swap.reason,
        swap.watch_until,
        swap.is_deposit_limit_reached,
    )


def is_watch_over(margin: str) -> str:
    return f"swaps.watch_until + {margin} < {READ_THROUGH}"


async def read_watched_addresses(connection: PoolConnectionProxy, asset: str, limits: DepositLimits) -> dict[str, UUID]:
    records = await connection.fetch(
        f"""
        SELECT deposit_address, id FROM swaps
        WHERE deposit_asset = $1 AND NOT is_deposit_limit_reached
            AND (status = ANY($2) OR (status = ANY($3) AND ({is_watch_over("$4")} AND {is_followed_to_the_end("$5")}) IS NOT TRUE))
        """,  # noqa: S608 - fixed parts of the query
        asset,
        ACTIVE_STATUSES,
        STATUSES_WATCHED_FOR_A_WHILE,
        limits.watch_margin,
        limits.longest_unread,
    )

    return {record["deposit_address"]: record["id"] for record in records}


async def set_missing_watch_deadlines(connection: PoolConnectionProxy, asset: str, watch_until: datetime) -> None:
    query = "UPDATE swaps SET watch_until = $3 WHERE deposit_asset = $1 AND status = ANY($2) AND watch_until IS NULL"

    await connection.execute(query, asset, STATUSES_WATCHED_FOR_A_WHILE, watch_until)


async def read_overdue_swaps(connection: PoolConnectionProxy, swap_ids: Collection[UUID], at: datetime) -> list[UUID]:
    records = await connection.fetch(
        """
        SELECT id FROM swaps
        WHERE id = ANY($1) AND status = $2 AND expires_at <= $3
            AND NOT EXISTS (SELECT FROM deposits WHERE deposits.swap_id = swaps.id AND deposits.is_main)
        ORDER BY expires_at
        """,
        list(swap_ids),
        SwapStatus.WAITING_DEPOSIT,
        at,
    )

    return [record["id"] for record in records]
