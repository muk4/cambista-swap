from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, TxKind, TxState
from cambista.domain.swap import FURTHER_REFUND_STATUSES, SwapStatus

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from asyncpg import Record
    from asyncpg.pool import PoolConnectionProxy

UNSETTLED_STATUSES = [SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING, SwapStatus.REFUNDING]
DEPOSITS = """
    SELECT deposits.id, deposits.swap_id, deposits.tx_hash, deposits.amount, deposits.is_main, deposits.state, deposits.confirmations,
        swaps.deposit_address
    FROM deposits JOIN swaps ON swaps.id = deposits.swap_id
"""
HAS_NO_PAYMENT = "NOT EXISTS (SELECT FROM payments WHERE payments.deposit_id = deposits.id)"


@dataclass(frozen=True)
class SavedDeposit:
    id: int
    swap_id: UUID
    deposit: Deposit
    is_main: bool
    state: TxState


def _saved_deposit(record: Record) -> SavedDeposit:
    deposit = Deposit(record["deposit_address"], record["tx_hash"], record["amount"])
    state = TxState(TxKind(record["state"]), record["confirmations"])

    return SavedDeposit(record["id"], record["swap_id"], deposit, record["is_main"], state)


async def read_main_deposit(connection: PoolConnectionProxy, swap_id: UUID) -> SavedDeposit | None:
    record = await connection.fetchrow(f"{DEPOSITS} WHERE deposits.is_main AND swaps.id = $1", swap_id)

    return None if record is None else _saved_deposit(record)


async def is_awaiting_its_refund(connection: PoolConnectionProxy, deposit_id: int) -> bool:
    query = f"SELECT EXISTS (SELECT FROM deposits WHERE id = $1 AND NOT is_main AND {HAS_NO_PAYMENT})"  # noqa: S608 - fixed parts of the query

    return await connection.fetchval(query, deposit_id)


async def read_deposits_to_confirm(connection: PoolConnectionProxy, asset: str) -> list[SavedDeposit]:
    query = f"""
        {DEPOSITS}
        WHERE swaps.deposit_asset = $1 AND (
            (deposits.is_main AND swaps.status = ANY($2) AND deposits.state <> $3)
            OR (NOT deposits.is_main AND swaps.status = ANY($4) AND {HAS_NO_PAYMENT})
        )
        ORDER BY deposits.id
    """
    records = await connection.fetch(query, asset, UNSETTLED_STATUSES, TxKind.CONFIRMED, FURTHER_REFUND_STATUSES)

    return [_saved_deposit(record) for record in records]


async def insert_deposit(connection: PoolConnectionProxy, swap_id: UUID, deposit: Deposit, *, is_main: bool, at: datetime) -> bool:
    inserted = await connection.fetchval(
        """
        INSERT INTO deposits (swap_id, tx_hash, amount, is_main, state, confirmations, detected_at) VALUES ($1, $2, $3, $4, $5, 0, $6)
        ON CONFLICT (swap_id, tx_hash) DO NOTHING RETURNING id
        """,
        swap_id,
        deposit.tx_hash,
        deposit.amount,
        is_main,
        TxKind.PENDING,
        at,
    )

    return inserted is not None


async def save_deposit_state(connection: PoolConnectionProxy, deposit_id: int, state: TxState) -> None:
    await connection.execute("UPDATE deposits SET state = $2, confirmations = $3 WHERE id = $1", deposit_id, state.kind, state.confirmations)
