from dataclasses import astuple, fields
from typing import TYPE_CHECKING

from cambista.domain.fees import RateType
from cambista.domain.swap import Swap, SwapStatus

if TYPE_CHECKING:
    from uuid import UUID

    from asyncpg import Connection
    from asyncpg.pool import PoolConnectionProxy

COLUMNS = ", ".join(column.name for column in fields(Swap))
PLACEHOLDERS = ", ".join(f"${number}" for number in range(1, len(fields(Swap)) + 1))


async def next_deposit_index(connection: Connection | PoolConnectionProxy) -> int:
    return await connection.fetchval("SELECT nextval('deposit_indexes')")


async def insert_swap(connection: Connection | PoolConnectionProxy, swap: Swap) -> None:
    await connection.execute(f"INSERT INTO swaps ({COLUMNS}) VALUES ({PLACEHOLDERS})", *astuple(swap))  # noqa: S608 - column names from the class


async def read_swap(connection: Connection | PoolConnectionProxy, swap_id: UUID) -> Swap | None:
    record = await connection.fetchrow(f"SELECT {COLUMNS} FROM swaps WHERE id = $1", swap_id)  # noqa: S608 - column names from the class

    if record is None:
        return None

    return Swap(
        id=record["id"],
        deposit_asset=record["deposit_asset"],
        payout_asset=record["payout_asset"],
        rate_type=RateType(record["rate_type"]),
        status=SwapStatus(record["status"]),
        deposit_amount=record["deposit_amount"],
        payout_amount=record["payout_amount"],
        rate=record["rate"],
        payout_address=record["payout_address"],
        refund_address=record["refund_address"],
        deposit_index=record["deposit_index"],
        deposit_address=record["deposit_address"],
        expires_at=record["expires_at"],
    )
