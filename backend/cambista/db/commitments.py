from typing import TYPE_CHECKING

from cambista.domain.funds import Commitments
from cambista.domain.swap import ACTIVE_STATUSES, SwapStatus

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy


async def count_active_swaps(connection: PoolConnectionProxy, deposit_asset: str) -> int:
    return await connection.fetchval("SELECT count(*) FROM swaps WHERE deposit_asset = $1 AND status = ANY($2)", deposit_asset, ACTIVE_STATUSES)


async def read_commitments(connection: PoolConnectionProxy, payout_asset: str, day_start: datetime) -> Commitments:
    records = await connection.fetch(
        """
        SELECT coalesce(sum(payout) FILTER (WHERE status = ANY($2)), 0) AS reserved,
            coalesce(sum(payout) FILTER (WHERE status = $3), 0) AS paid_out,
            coalesce(sum(payout) FILTER (WHERE (status = ANY($2) OR status = $3) AND created_at >= $4), 0) AS today
        FROM (
            SELECT swaps.status, swaps.created_at,
                coalesce(swaps.payout_amount, swaps.reserved_amount, swaps.deposit_amount * sent.price_usd / received.price_usd) AS payout
            FROM swaps
                LEFT JOIN prices AS sent ON sent.asset = swaps.deposit_asset
                LEFT JOIN prices AS received ON received.asset = swaps.payout_asset
            WHERE swaps.payout_asset = $1
        ) AS payouts
        """,
        payout_asset,
        ACTIVE_STATUSES,
        SwapStatus.COMPLETED,
        day_start,
    )

    return Commitments(records[0]["reserved"], records[0]["paid_out"], records[0]["today"])
