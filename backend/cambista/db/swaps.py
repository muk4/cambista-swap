from dataclasses import astuple, fields
from typing import TYPE_CHECKING

from cambista.domain.fees import RateType
from cambista.domain.swap import Swap, SwapReason, SwapStatus

if TYPE_CHECKING:
    from datetime import datetime
    from decimal import Decimal
    from uuid import UUID

    from asyncpg import Connection, Record
    from asyncpg.pool import PoolConnectionProxy

WATCHED_STATUSES = [SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING, SwapStatus.PAYING_OUT, SwapStatus.REFUNDING]
COLUMNS = ", ".join(column.name for column in fields(Swap))
PLACEHOLDERS = ", ".join(f"${number}" for number in range(3, len(fields(Swap)) + 3))


async def next_deposit_index(connection: Connection | PoolConnectionProxy) -> int:
    return await connection.fetchval("SELECT nextval('deposit_indexes')")


async def insert_swap(connection: Connection | PoolConnectionProxy, swap: Swap, reserved_amount: Decimal, created_at: datetime) -> None:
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
    )


async def read_swap(connection: Connection | PoolConnectionProxy, swap_id: UUID) -> Swap | None:
    record = await connection.fetchrow(f"SELECT {COLUMNS} FROM swaps WHERE id = $1", swap_id)  # noqa: S608 - column names from the class

    return None if record is None else _swap(record)


async def lock_swap(connection: PoolConnectionProxy, swap_id: UUID) -> Swap:
    records = await connection.fetch(f"SELECT {COLUMNS} FROM swaps WHERE id = $1 FOR UPDATE", swap_id)  # noqa: S608 - column names from the class

    return _swap(records[0])


async def save_progress(connection: PoolConnectionProxy, swap: Swap) -> None:
    await connection.execute(
        "UPDATE swaps SET status = $2, payout_amount = $3, rate = $4, reason = $5 WHERE id = $1",
        swap.id,
        swap.status,
        swap.payout_amount,
        swap.rate,
        swap.reason,
    )


async def read_watched_addresses(connection: PoolConnectionProxy, asset: str) -> dict[str, UUID]:
    query = "SELECT deposit_address, id FROM swaps WHERE deposit_asset = $1 AND status = ANY($2)"

    return {record["deposit_address"]: record["id"] for record in await connection.fetch(query, asset, WATCHED_STATUSES)}
