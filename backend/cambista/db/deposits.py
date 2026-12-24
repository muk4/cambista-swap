from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, TxKind, TxState
from cambista.domain.confirm_window import ConfirmWindow
from cambista.domain.swap import FURTHER_REFUND_STATUSES, SwapStatus

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from asyncpg import Record
    from asyncpg.pool import PoolConnectionProxy

UNSETTLED_STATUSES = [SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING, SwapStatus.REFUNDING]
DEPOSITS = """
    SELECT deposits.id, deposits.swap_id, deposits.tx_hash, deposits.amount, deposits.is_main, deposits.state, deposits.confirmations,
        deposits.detected_at, deposits.confirm_deadline, deposits.answered_at, deposits.gone_since, swaps.deposit_address
    FROM deposits JOIN swaps ON swaps.id = deposits.swap_id
"""
HAS_NO_PAYMENT = "NOT EXISTS (SELECT FROM payments WHERE payments.deposit_id = deposits.id)"
HAS_AN_UNCONFIRMED_MAIN_DEPOSIT = "EXISTS (SELECT FROM deposits AS main WHERE main.swap_id = swaps.id AND main.is_main AND main.state <> $3)"


@dataclass(frozen=True)
class SavedDeposit:
    id: int
    swap_id: UUID
    deposit: Deposit
    is_main: bool
    state: TxState
    detected_at: datetime
    window: ConfirmWindow | None
    gone_since: datetime | None


def _saved_deposit(record: Record) -> SavedDeposit:
    deposit = Deposit(record["deposit_address"], record["tx_hash"], record["amount"])
    state = TxState(TxKind(record["state"]), record["confirmations"])
    window = None if record["confirm_deadline"] is None else ConfirmWindow(record["confirm_deadline"], record["answered_at"])

    return SavedDeposit(record["id"], record["swap_id"], deposit, record["is_main"], state, record["detected_at"], window, record["gone_since"])


async def read_main_deposit(connection: PoolConnectionProxy, swap_id: UUID) -> SavedDeposit | None:
    record = await connection.fetchrow(f"{DEPOSITS} WHERE deposits.is_main AND swaps.id = $1", swap_id)

    return None if record is None else _saved_deposit(record)


async def read_unpaid_deposits(connection: PoolConnectionProxy, swap_id: UUID) -> list[SavedDeposit]:
    records = await connection.fetch(f"{DEPOSITS} WHERE swaps.id = $1 AND {HAS_NO_PAYMENT} ORDER BY deposits.id", swap_id)

    return [_saved_deposit(record) for record in records]


async def read_deposits_to_confirm(connection: PoolConnectionProxy, asset: str, at: datetime, lost_before: datetime) -> list[SavedDeposit]:
    query = f"""
        {DEPOSITS}
        WHERE swaps.deposit_asset = $1 AND {HAS_NO_PAYMENT} AND (
            (swaps.status = ANY($2) AND {HAS_AN_UNCONFIRMED_MAIN_DEPOSIT})
            OR (NOT deposits.is_main AND swaps.status = ANY($4) AND (
                deposits.confirm_deadline IS NULL OR deposits.confirm_deadline > $5 OR deposits.answered_at <= $6
                OR (deposits.confirmations > 0 AND deposits.state = ANY($7))
            ))
        )
        ORDER BY deposits.id
    """
    records = await connection.fetch(
        query, asset, UNSETTLED_STATUSES, TxKind.CONFIRMED, FURTHER_REFUND_STATUSES, at, lost_before, [TxKind.PENDING, TxKind.CONFIRMED]
    )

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


async def save_deposit_answer(
    connection: PoolConnectionProxy, deposit_id: int, state: TxState, window: ConfirmWindow, gone_since: datetime | None
) -> None:
    await connection.execute(
        "UPDATE deposits SET state = $2, confirmations = $3, confirm_deadline = $4, answered_at = $5, gone_since = $6 WHERE id = $1",
        deposit_id,
        state.kind,
        state.confirmations,
        window.deadline,
        window.answered_at,
        gone_since,
    )


async def hand_over_the_main_place(connection: PoolConnectionProxy, swap_id: UUID, deposit_id: int) -> None:
    await connection.execute("UPDATE deposits SET is_main = false WHERE swap_id = $1 AND is_main", swap_id)
    await connection.execute("UPDATE deposits SET is_main = true WHERE id = $1", deposit_id)
