from typing import TYPE_CHECKING

from cambista.chains.base import TxKind
from cambista.domain.events import EventType
from cambista.domain.funds import Commitments
from cambista.domain.swap import ACTIVE_STATUSES, SwapReason, SwapStatus

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.funds import Wallet


async def count_active_swaps(connection: PoolConnectionProxy, deposit_asset: str) -> int:
    return await connection.fetchval("SELECT count(*) FROM swaps WHERE deposit_asset = $1 AND status = ANY($2)", deposit_asset, ACTIVE_STATUSES)


async def read_commitments(connection: PoolConnectionProxy, payout_asset: str, day_start: datetime, wallet: Wallet | None) -> Commitments:
    records = await connection.fetch(
        """
        WITH settling AS (SELECT swap_id FROM events WHERE type = $5 AND created_at >= $6),
        certain_refunds AS (
            SELECT swaps.id FROM swaps LEFT JOIN deposits ON deposits.swap_id = swaps.id AND deposits.is_main
            WHERE swaps.status = $7 AND (swaps.reason = $8 OR deposits.state = $9)
        ),
        payouts AS (
            SELECT swaps.status = ANY($2) AS is_active, swaps.id IN (SELECT swap_id FROM settling) AS is_settling, swaps.created_at,
                coalesce(swaps.payout_amount, swaps.reserved_amount, swaps.deposit_amount * sent.price_usd / received.price_usd) AS payout
            FROM swaps
                LEFT JOIN prices AS sent ON sent.asset = swaps.deposit_asset
                LEFT JOIN prices AS received ON received.asset = swaps.payout_asset
            WHERE swaps.payout_asset = $1 AND (
                (swaps.status = ANY($2) AND swaps.id NOT IN (SELECT id FROM certain_refunds))
                OR (swaps.status = $3 AND (swaps.created_at >= $4 OR swaps.id IN (SELECT swap_id FROM settling)))
            )
        )
        SELECT coalesce(sum(payout) FILTER (WHERE is_active), 0) AS reserved,
            coalesce(sum(payout) FILTER (WHERE is_settling), 0) AS settling,
            coalesce(sum(payout) FILTER (WHERE created_at >= $4), 0) AS today
        FROM payouts
        """,
        payout_asset,
        ACTIVE_STATUSES,
        SwapStatus.COMPLETED,
        day_start,
        EventType.SWAP_COMPLETED,
        day_start if wallet is None else wallet.settled_before,
        SwapStatus.REFUNDING,
        SwapReason.LATE_DEPOSIT,
        TxKind.CONFIRMED,
    )

    return Commitments(records[0]["reserved"], records[0]["settling"], records[0]["today"])
