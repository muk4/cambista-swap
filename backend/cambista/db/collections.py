from typing import TYPE_CHECKING

from cambista.chains.base import TxKind
from cambista.db.swaps import is_watch_over
from cambista.domain.collection import Collectable
from cambista.domain.payment import PaymentKind, PaymentStatus
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.collection import CollectionTries
    from cambista.domain.deposit_limits import DepositLimits

PAYMENT_OF_A_DEPOSIT = f"payments.deposit_id = deposits.id AND payments.kind IN ('{PaymentKind.PAYOUT}', '{PaymentKind.REFUND}')"
NEVER_CONFIRMED = f"('{TxKind.DEAD}', '{TxKind.REVERTED}')"


def owes_nothing(now: str, further: str, margin: str) -> str:
    waits_for_an_answer = f"""
        payments.id IS NULL AND deposits.state NOT IN {NEVER_CONFIRMED}
        AND (deposits.confirmations > 0 OR deposits.confirm_deadline IS NULL OR deposits.confirm_deadline > {now})
    """

    return f"""
        swaps.status = '{SwapStatus.COMPLETED}' AND NOT swaps.is_deposit_limit_reached
        AND {is_watch_over(margin)} AND swaps.unread_since IS NULL
        AND NOT EXISTS (SELECT FROM deposits WHERE deposits.swap_id = swaps.id OFFSET {further})
        AND NOT EXISTS (
            SELECT FROM deposits LEFT JOIN payments ON {PAYMENT_OF_A_DEPOSIT}
            WHERE deposits.swap_id = swaps.id AND (payments.status <> '{PaymentStatus.CONFIRMED}' OR ({waits_for_an_answer}))
        )
    """  # noqa: S608 - fixed parts of the query


async def is_nothing_owed(connection: PoolConnectionProxy, swap_id: UUID, now: datetime, limits: DepositLimits) -> bool:
    query = f"SELECT EXISTS (SELECT FROM swaps WHERE id = $1 AND {owes_nothing('$2', '$3', '$4')})"  # noqa: S608 - fixed parts of the query

    return await connection.fetchval(query, swap_id, now, limits.further_deposits, limits.watch_margin)


async def read_next_collectable(
    connection: PoolConnectionProxy, asset: str, now: datetime, tries: CollectionTries, limits: DepositLimits
) -> Collectable | None:
    record = await connection.fetchrow(
        f"""
        SELECT swaps.id, swaps.deposit_address,
            (SELECT amount FROM deposits WHERE deposits.swap_id = swaps.id AND deposits.is_main) AS settled,
            EXISTS (
                SELECT FROM deposits LEFT JOIN payments ON {PAYMENT_OF_A_DEPOSIT} WHERE deposits.swap_id = swaps.id AND payments.id IS NULL
            ) AS has_lost_deposits
        FROM swaps LEFT JOIN collections ON collections.swap_id = swaps.id
        WHERE swaps.deposit_asset = $1 AND (collections.swap_id IS NULL OR (
            collections.tries < $5 AND collections.tried_at <= $6 AND NOT EXISTS (
                SELECT FROM payments LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id
                WHERE payments.id = collections.payment_id AND (payments.status <> '{PaymentStatus.FAILED}' OR payment_txs.id IS NOT NULL)
            )
        )) AND swaps.id <> ALL($7) AND NOT EXISTS (
            SELECT FROM payments JOIN swaps ON swaps.id = payments.swap_id
            WHERE payments.kind = '{PaymentKind.SWEEP}' AND payments.asset = $1 AND (
                payments.status = '{PaymentStatus.SENT}' OR (payments.status = '{PaymentStatus.QUEUED}' AND {owes_nothing("$2", "$3", "$4")})
            )
        ) AND {owes_nothing("$2", "$3", "$4")}
        ORDER BY swaps.watch_until, swaps.id LIMIT 1
        """,  # noqa: S608 - fixed parts of the query
        asset,
        now,
        limits.further_deposits,
        limits.watch_margin,
        tries.limit,
        tries.last_before,
        tries.unanswered,
    )

    return None if record is None else Collectable(record["id"], record["deposit_address"], record["settled"], record["has_lost_deposits"])


async def note_collection(connection: PoolConnectionProxy, swap_id: UUID, payment_id: int | None, at: datetime) -> None:
    await connection.execute(
        """
        INSERT INTO collections (swap_id, payment_id, tried_at) VALUES ($1, $2, $3)
        ON CONFLICT (swap_id) DO UPDATE SET payment_id = excluded.payment_id, tries = collections.tries + 1, tried_at = excluded.tried_at
        """,
        swap_id,
        payment_id,
        at,
    )
