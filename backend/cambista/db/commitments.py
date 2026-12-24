from typing import TYPE_CHECKING

from cambista.chains.base import OPEN_KINDS, TxKind
from cambista.domain.events import EventType
from cambista.domain.funds import Commitments
from cambista.domain.payment import PaymentKind, PaymentStatus
from cambista.domain.swap import ACTIVE_STATUSES, SwapReason, SwapStatus

UNSENT_AND_SENT = (PaymentStatus.QUEUED, PaymentStatus.RETRY_WAIT, PaymentStatus.SENT)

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
        given_up AS (
            SELECT payments.swap_id, payment_txs.state = ANY($12) AS is_open, payment_txs.state = $9 AND payment_txs.answered_at >= $6 AS is_settling
            FROM payments JOIN payment_txs ON payment_txs.payment_id = payments.id
            WHERE payments.kind = $10 AND payments.status = $11 AND (payment_txs.state = ANY($12) OR payment_txs.state = $9)
        ),
        payouts AS (
            SELECT swaps.status = ANY($2) OR coalesce(given_up.is_open, false) AS is_reserved,
                swaps.id IN (SELECT swap_id FROM settling) OR coalesce(given_up.is_settling, false) AS is_settling, swaps.created_at,
                coalesce(swaps.payout_amount, swaps.reserved_amount, swaps.deposit_amount * sent.price_usd / received.price_usd) AS payout
            FROM swaps
                LEFT JOIN prices AS sent ON sent.asset = swaps.deposit_asset
                LEFT JOIN prices AS received ON received.asset = swaps.payout_asset
                LEFT JOIN given_up ON given_up.swap_id = swaps.id
            WHERE swaps.payout_asset = $1 AND (
                (swaps.status = ANY($2) AND swaps.id NOT IN (SELECT id FROM certain_refunds))
                OR (swaps.status = $3 AND (swaps.created_at >= $4 OR swaps.id IN (SELECT swap_id FROM settling)))
                OR given_up.swap_id IS NOT NULL
            )
        ),
        faucet AS (
            SELECT payments.amount AS payout,
                payments.status = ANY($14) OR coalesce(payments.status = $11 AND payment_txs.state = ANY($12), false) AS is_reserved,
                coalesce(payment_txs.state = $9 AND payment_txs.answered_at >= $6, false) AS is_settling
            FROM payments LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id
            WHERE payments.asset = $1 AND payments.kind = $13
        ),
        owed AS (
            SELECT payout, is_reserved, is_settling, created_at >= $4 AS is_today FROM payouts
            UNION ALL
            SELECT payout, is_reserved, is_settling, false FROM faucet
        )
        SELECT coalesce(sum(payout) FILTER (WHERE is_reserved), 0) AS reserved,
            coalesce(sum(payout) FILTER (WHERE is_settling), 0) AS settling,
            coalesce(sum(payout) FILTER (WHERE is_today), 0) AS today
        FROM owed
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
        PaymentKind.PAYOUT,
        PaymentStatus.FAILED,
        OPEN_KINDS,
        PaymentKind.FAUCET,
        UNSENT_AND_SENT,
    )

    return Commitments(records[0]["reserved"], records[0]["settling"], records[0]["today"])
