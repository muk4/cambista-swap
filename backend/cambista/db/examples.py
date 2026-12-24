from typing import TYPE_CHECKING

from cambista.chains.base import OPEN_KINDS, TxKind
from cambista.domain.example import OpenDeposits
from cambista.domain.payment import PaymentKind, PaymentStatus
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy


async def count_examples(connection: PoolConnectionProxy, since: datetime) -> int:
    return await connection.fetchval("SELECT count(*) FROM swaps WHERE is_example AND created_at >= $1", since)


async def read_open_deposits(connection: PoolConnectionProxy, asset: str, settled_before: datetime) -> OpenDeposits:
    records = await connection.fetch(
        """
        SELECT coalesce(sum(payments.amount), 0) AS amount, count(*) AS count
        FROM payments JOIN swaps ON swaps.id = payments.swap_id LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.asset = $1 AND payments.kind = $2 AND (
            payments.status = $3 OR (payments.status = ANY($4) AND swaps.status = $5)
            OR (payments.status = $6 AND payment_txs.state = ANY($7))
            OR (payment_txs.state = $8 AND payment_txs.answered_at >= $9)
        )
        """,
        asset,
        PaymentKind.EXAMPLE_DEPOSIT,
        PaymentStatus.SENT,
        (PaymentStatus.QUEUED, PaymentStatus.RETRY_WAIT),
        SwapStatus.WAITING_DEPOSIT,
        PaymentStatus.FAILED,
        OPEN_KINDS,
        TxKind.CONFIRMED,
        settled_before,
    )

    return OpenDeposits(records[0]["amount"], records[0]["count"])
