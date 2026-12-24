from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, TxKind, TxState
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from asyncpg import Record
    from asyncpg.pool import PoolConnectionProxy

UNSETTLED_STATUSES = [SwapStatus.WAITING_DEPOSIT, SwapStatus.CONFIRMING, SwapStatus.REFUNDING]
MAIN_DEPOSITS = """
    SELECT deposits.id, deposits.swap_id, deposits.tx_hash, deposits.amount, deposits.state, deposits.confirmations, swaps.deposit_address
    FROM deposits JOIN swaps ON swaps.id = deposits.swap_id
    WHERE deposits.is_main
"""


@dataclass(frozen=True)
class MainDeposit:
    id: int
    swap_id: UUID
    deposit: Deposit
    state: TxState


def _main_deposit(record: Record) -> MainDeposit:
    deposit = Deposit(record["deposit_address"], record["tx_hash"], record["amount"])

    return MainDeposit(record["id"], record["swap_id"], deposit, TxState(TxKind(record["state"]), record["confirmations"]))


async def read_main_deposit(connection: PoolConnectionProxy, swap_id: UUID) -> MainDeposit | None:
    record = await connection.fetchrow(f"{MAIN_DEPOSITS} AND swaps.id = $1", swap_id)

    return None if record is None else _main_deposit(record)


async def read_deposits_to_confirm(connection: PoolConnectionProxy, asset: str) -> list[MainDeposit]:
    query = f"{MAIN_DEPOSITS} AND swaps.deposit_asset = $1 AND swaps.status = ANY($2) AND deposits.state <> $3 ORDER BY deposits.id"

    return [_main_deposit(record) for record in await connection.fetch(query, asset, UNSETTLED_STATUSES, TxKind.CONFIRMED)]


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
