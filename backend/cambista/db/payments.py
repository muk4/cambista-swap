import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import SignedTx, TxKind
from cambista.domain.payment import Payment, PaymentKind, PaymentStatus

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID

    from asyncpg import Record
    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import TxState
    from cambista.domain.swap import Swap


@dataclass(frozen=True)
class SentPayment:
    payment: Payment
    tx: SignedTx


@dataclass(frozen=True)
class Ledger:
    sent: list[SentPayment]
    queued: list[Payment]
    last_tx_id: int | None


@dataclass(frozen=True)
class Payout:
    received_amount: Decimal
    confirmations: int


def _payment(record: Record) -> Payment:
    return Payment(record["id"], record["swap_id"], record["to_address"], record["amount"])


def _sent_payment(record: Record) -> SentPayment:
    tx = SignedTx(record["tx_hash"], record["raw_tx"], json.loads(record["chain_data"]), record["tx_amount"])

    return SentPayment(_payment(record), tx)


async def insert_payout(connection: PoolConnectionProxy, swap: Swap, deposit_id: int) -> None:
    await connection.execute(
        "INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status) VALUES ($1, $2, $3, $4, $5, $6, $7)",
        PaymentKind.PAYOUT,
        swap.id,
        deposit_id,
        swap.payout_asset,
        swap.payout_address,
        swap.payout_amount,
        PaymentStatus.QUEUED,
    )


async def read_last_tx_id(connection: PoolConnectionProxy, asset: str) -> int | None:
    query = "SELECT max(payment_txs.id) FROM payment_txs JOIN payments ON payments.id = payment_txs.payment_id WHERE payments.asset = $1"

    return await connection.fetchval(query, asset)


async def read_ledger(connection: PoolConnectionProxy, asset: str) -> Ledger:
    sent = await connection.fetch(
        """
        SELECT payments.id, payments.swap_id, payments.to_address, payments.amount,
            payment_txs.tx_hash, payment_txs.raw_tx, payment_txs.chain_data, payment_txs.amount AS tx_amount
        FROM payments JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.asset = $1 AND payments.status = $2 ORDER BY payments.id
        """,
        asset,
        PaymentStatus.SENT,
    )
    queued = await connection.fetch(
        "SELECT id, swap_id, to_address, amount FROM payments WHERE asset = $1 AND status = $2 ORDER BY id",
        asset,
        PaymentStatus.QUEUED,
    )

    return Ledger(list(map(_sent_payment, sent)), list(map(_payment, queued)), await read_last_tx_id(connection, asset))


async def lock_payment(connection: PoolConnectionProxy, payment_id: int) -> PaymentStatus:
    return PaymentStatus(await connection.fetchval("SELECT status FROM payments WHERE id = $1 FOR UPDATE", payment_id))


async def read_tx_confirmations(connection: PoolConnectionProxy, payment_id: int) -> int | None:
    return await connection.fetchval("SELECT confirmations FROM payment_txs WHERE payment_id = $1", payment_id)


async def insert_tx(connection: PoolConnectionProxy, payment_id: int, tx: SignedTx) -> None:
    await connection.execute(
        """
        INSERT INTO payment_txs (payment_id, tx_hash, raw_tx, chain_data, amount, state, confirmations) VALUES ($1, $2, $3, $4, $5, $6, 0)
        """,
        payment_id,
        tx.tx_hash,
        tx.raw_tx,
        json.dumps(dict(tx.chain_data)),
        tx.amount,
        TxKind.UNKNOWN,
    )


async def save_payment_status(connection: PoolConnectionProxy, payment_id: int, status: PaymentStatus) -> None:
    await connection.execute("UPDATE payments SET status = $2 WHERE id = $1", payment_id, status)


async def save_tx_state(connection: PoolConnectionProxy, payment_id: int, state: TxState) -> None:
    await connection.execute(
        "UPDATE payment_txs SET state = $2, confirmations = $3 WHERE payment_id = $1", payment_id, state.kind, state.confirmations
    )


async def read_payout(connection: PoolConnectionProxy, swap_id: UUID) -> Payout | None:
    record = await connection.fetchrow(
        """
        SELECT deposits.amount, coalesce(payment_txs.confirmations, 0) AS confirmations
        FROM payments JOIN deposits ON deposits.id = payments.deposit_id LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.swap_id = $1 AND payments.kind = $2
        """,
        swap_id,
        PaymentKind.PAYOUT,
    )

    return None if record is None else Payout(record["amount"], record["confirmations"])
