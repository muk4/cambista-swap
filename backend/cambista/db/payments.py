import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import asyncpg

from cambista.chains.base import OPEN_KINDS, TEST_WALLET_INDEX, SignedTx, TxKind
from cambista.db.collections import owes_nothing
from cambista.db.deposits import returned_deposits
from cambista.domain.confirm_window import ConfirmWindow
from cambista.domain.payment import Payment, PaymentKind, PaymentStatus
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime, timedelta
    from decimal import Decimal
    from uuid import UUID

    from asyncpg import Record
    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import TxState
    from cambista.domain.deposit_limits import DepositLimits
    from cambista.domain.swap import Swap


PAYMENTS = "payments LEFT JOIN swaps ON swaps.id = payments.swap_id LEFT JOIN deposits ON deposits.id = payments.deposit_id"
LEAVES_A_DEPOSIT_ADDRESS = "payments.kind IN ('refund', 'sweep')"
FROM_INDEX = f"""
    CASE WHEN {LEAVES_A_DEPOSIT_ADDRESS} THEN swaps.deposit_index
        WHEN payments.kind = 'example_deposit' THEN {TEST_WALLET_INDEX} END AS from_index
"""
IS_MAIN = "coalesce(deposits.is_main, false) AS is_main"
LEAVES_WITH_DEPOSIT = """
    CASE payments.kind WHEN 'refund' THEN deposits.tx_hash
        WHEN 'sweep' THEN (SELECT main.tx_hash FROM deposits AS main WHERE main.swap_id = payments.swap_id AND main.is_main) END AS deposit_hash
"""
COLUMNS = f"""
    payments.id, payments.kind, payments.swap_id, {FROM_INDEX}, payments.to_address, payments.amount, payments.attempts, {IS_MAIN},
    {LEAVES_WITH_DEPOSIT}
"""
TXS = f"""
    SELECT {COLUMNS}, payment_txs.tx_hash, payment_txs.raw_tx, payment_txs.chain_data, payment_txs.amount AS tx_amount,
        payment_txs.refusals, payment_txs.answered_at
    FROM {PAYMENTS} JOIN payment_txs ON payment_txs.payment_id = payments.id
    WHERE payments.asset = $1 AND payments.status = $2
"""  # noqa: S608 - fixed parts of the query
REFUSED_VALUES = (asyncpg.DataError, asyncpg.IntegrityConstraintViolationError, asyncpg.ProgramLimitExceededError, TypeError)


class UnsavableTxError(Exception):
    pass


@dataclass(frozen=True)
class SentPayment:
    payment: Payment
    tx: SignedTx
    refusals: int
    answered_at: datetime | None


@dataclass(frozen=True)
class LastTx:
    id: int
    chain_data: dict[str, str]


@dataclass(frozen=True)
class Ledger:
    sent: list[SentPayment]
    given_up: list[SentPayment]
    ready: list[Payment]
    last_txs: dict[int | None, LastTx]
    recent_payouts: tuple[dict[str, str], ...]

    def part(self, *, collections: bool) -> Ledger:
        return replace(
            self,
            sent=[sent for sent in self.sent if sent.payment.is_collection is collections],
            given_up=[sent for sent in self.given_up if sent.payment.is_collection is collections],
            ready=[payment for payment in self.ready if payment.is_collection is collections],
        )


@dataclass(frozen=True)
class Progress:
    status: PaymentStatus
    attempts: int


@dataclass(frozen=True)
class Signing:
    status: PaymentStatus
    tx_hash: str | None


@dataclass(frozen=True)
class MainPayment:
    kind: PaymentKind
    sent_amount: Decimal | None
    confirmations: int
    confirmed_tx_hash: str | None


def _payment(record: Record) -> Payment:
    return Payment(
        id=record["id"],
        kind=PaymentKind(record["kind"]),
        swap_id=record["swap_id"],
        from_index=record["from_index"],
        to_address=record["to_address"],
        amount=record["amount"],
        attempts=record["attempts"],
        is_main=record["is_main"],
        deposit_hash=record["deposit_hash"],
    )


def _swap_status(record: Record) -> SwapStatus | None:
    return None if record["swap_status"] is None else SwapStatus(record["swap_status"])


def _sent_payment(record: Record) -> SentPayment:
    tx = SignedTx(record["tx_hash"], record["raw_tx"], json.loads(record["chain_data"]), record["tx_amount"])

    return SentPayment(_payment(record), tx, record["refusals"], record["answered_at"])


async def _queue_payment(connection: PoolConnectionProxy, *values: object) -> int:
    query = "INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status) VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id"

    return await connection.fetchval(query, *values, PaymentStatus.QUEUED)


async def insert_payout(connection: PoolConnectionProxy, swap: Swap, deposit_id: int) -> None:
    await _queue_payment(connection, PaymentKind.PAYOUT, swap.id, deposit_id, swap.payout_asset, swap.payout_address, swap.payout_amount)


async def insert_refund(connection: PoolConnectionProxy, swap: Swap, deposit_id: int, received: Decimal) -> None:
    await _queue_payment(connection, PaymentKind.REFUND, swap.id, deposit_id, swap.deposit_asset, swap.refund_address, received)


async def insert_collection(connection: PoolConnectionProxy, swap_id: UUID, asset: str, to_address: str, amount: Decimal) -> int:
    return await _queue_payment(connection, PaymentKind.SWEEP, swap_id, None, asset, to_address, amount)


async def insert_faucet_payment(connection: PoolConnectionProxy, asset: str, to_address: str, amount: Decimal) -> int:
    return await _queue_payment(connection, PaymentKind.FAUCET, None, None, asset, to_address, amount)


async def insert_example_deposit(connection: PoolConnectionProxy, swap: Swap) -> None:
    values = (swap.id, None, swap.deposit_asset, swap.deposit_address, swap.deposit_amount)
    await _queue_payment(connection, PaymentKind.EXAMPLE_DEPOSIT, *values)


async def read_signing(connection: PoolConnectionProxy, payment_id: int) -> Signing:
    query = """
        SELECT payments.status, payment_txs.tx_hash FROM payments LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.id = $1
    """
    records = await connection.fetch(query, payment_id)

    return Signing(PaymentStatus(records[0]["status"]), records[0]["tx_hash"])


async def read_last_txs(connection: PoolConnectionProxy, asset: str, from_indexes: Collection[int | None]) -> dict[int | None, LastTx]:
    records = await connection.fetch(
        f"""
        SELECT DISTINCT ON (1) {FROM_INDEX}, payment_txs.id AS last_id, payment_txs.chain_data
        FROM {PAYMENTS} JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.asset = $1 AND (NOT {LEAVES_A_DEPOSIT_ADDRESS} OR swaps.deposit_index = ANY($2)) ORDER BY 1, payment_txs.id DESC
        """,  # noqa: S608 - fixed parts of the query
        asset,
        list(from_indexes),
    )

    return {record["from_index"]: LastTx(record["last_id"], json.loads(record["chain_data"])) for record in records}


async def read_recent_payouts(connection: PoolConnectionProxy, asset: str, limit: int) -> tuple[dict[str, str], ...]:
    records = await connection.fetch(
        f"""
        SELECT payment_txs.chain_data FROM payments JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.asset = $1 AND NOT {LEAVES_A_DEPOSIT_ADDRESS} AND payments.kind <> $2 AND payment_txs.state <> $3
        ORDER BY payment_txs.id DESC LIMIT $4
        """,  # noqa: S608 - fixed parts of the query
        asset,
        PaymentKind.EXAMPLE_DEPOSIT,
        TxKind.DEAD,
        limit,
    )

    return tuple(json.loads(record["chain_data"]) for record in records)


async def read_payments_from(connection: PoolConnectionProxy, asset: str, addresses: Collection[str]) -> dict[str, set[str]]:
    records = await connection.fetch(
        f"""
        SELECT swaps.deposit_address, array_agg(payment_txs.tx_hash) AS tx_hashes
        FROM {PAYMENTS} JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.asset = $1 AND swaps.deposit_address = ANY($2) AND payment_txs.state <> $3 AND payments.kind <> $4
        GROUP BY swaps.deposit_address
        """,  # noqa: S608 - fixed parts of the query
        asset,
        list(addresses),
        TxKind.DEAD,
        PaymentKind.EXAMPLE_DEPOSIT,
    )

    return {record["deposit_address"]: set(record["tx_hashes"]) for record in records}


async def read_ledger(connection: PoolConnectionProxy, asset: str, now: datetime, limits: DepositLimits, recent: int = 0) -> Ledger:
    sent = await connection.fetch(f"{TXS} ORDER BY deposits.is_main DESC NULLS LAST, payments.id", asset, PaymentStatus.SENT)
    given_up = await connection.fetch(
        f"{TXS} AND payment_txs.state = ANY($3) ORDER BY payments.id",
        asset,
        PaymentStatus.FAILED,
        OPEN_KINDS,
    )
    records = await connection.fetch(
        f"""
        WITH ready AS (
            SELECT {COLUMNS}, payments.deposit_id, swaps.status AS swap_status FROM {PAYMENTS}
            WHERE payments.asset = $1 AND payments.kind = ANY($7)
                AND (payments.status = $2 OR (payments.status = $3 AND payments.next_attempt_at <= $4))
                AND (payments.kind <> 'sweep' OR ({owes_nothing("$4", "$5", "$6")}))
        )
        SELECT * FROM ready WHERE deposit_id IS NULL OR is_main OR deposit_id IN ({returned_deposits("SELECT swap_id FROM ready", "$5")})
        ORDER BY kind = 'sweep', deposit_id IS NULL, is_main DESC, id
        """,  # noqa: S608 - fixed parts of the query
        asset,
        PaymentStatus.QUEUED,
        PaymentStatus.RETRY_WAIT,
        now,
        limits.further_deposits,
        limits.watch_margin,
        list(PaymentKind),
    )
    ready = [payment for record in records if (payment := _payment(record)).is_due(_swap_status(record))]

    is_payout_ready = any(payment.from_index is None for payment in ready)

    return Ledger(
        sent=list(map(_sent_payment, sent)),
        given_up=list(map(_sent_payment, given_up)),
        ready=ready,
        last_txs=await read_last_txs(connection, asset, {payment.from_index for payment in ready}),
        recent_payouts=await read_recent_payouts(connection, asset, recent) if is_payout_ready else (),
    )


async def read_stuck_networks(connection: PoolConnectionProxy) -> list[str]:
    records = await connection.fetch(
        """
        SELECT DISTINCT payments.asset FROM payments JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.status = $1 AND payment_txs.state = ANY($2) AND payment_txs.confirmations = 0
        ORDER BY payments.asset
        """,
        PaymentStatus.FAILED,
        OPEN_KINDS,
    )

    return [record["asset"] for record in records]


async def lock_payment(connection: PoolConnectionProxy, payment_id: int) -> Progress:
    records = await connection.fetch("SELECT status, attempts FROM payments WHERE id = $1 FOR UPDATE", payment_id)

    return Progress(PaymentStatus(records[0]["status"]), records[0]["attempts"])


async def read_tx_confirmations(connection: PoolConnectionProxy, payment_id: int) -> int | None:
    return await connection.fetchval("SELECT confirmations FROM payment_txs WHERE payment_id = $1", payment_id)


async def insert_tx(connection: PoolConnectionProxy, payment_id: int, tx: SignedTx) -> None:
    try:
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
    except REFUSED_VALUES as error:
        raise UnsavableTxError from error


async def save_payment_status(connection: PoolConnectionProxy, payment_id: int, status: PaymentStatus) -> None:
    await connection.execute("UPDATE payments SET status = $2 WHERE id = $1", payment_id, status)


async def save_retry(connection: PoolConnectionProxy, payment_id: int, attempts: int, next_attempt_at: datetime) -> None:
    await connection.execute(
        "UPDATE payments SET status = $2, attempts = $3, next_attempt_at = $4 WHERE id = $1",
        payment_id,
        PaymentStatus.RETRY_WAIT,
        attempts,
        next_attempt_at,
    )


async def move_retries(connection: PoolConnectionProxy, asset: str, since: datetime, by: timedelta, latest: datetime) -> None:
    await connection.execute(
        """
        UPDATE payments SET next_attempt_at = least(next_attempt_at + $4, $5)
        WHERE asset = $1 AND status = $2 AND next_attempt_at > $3 AND next_attempt_at < $5
        """,
        asset,
        PaymentStatus.RETRY_WAIT,
        since,
        by,
        latest,
    )


async def read_confirm_window(connection: PoolConnectionProxy, payment_id: int) -> ConfirmWindow | None:
    record = await connection.fetchrow(
        """
        SELECT payments.confirm_deadline, payment_txs.answered_at, payment_txs.refusals
        FROM payments JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE payments.id = $1 AND payments.confirm_deadline IS NOT NULL
        """,
        payment_id,
    )

    return None if record is None else ConfirmWindow(record["confirm_deadline"], record["answered_at"], record["refusals"])


async def save_confirm_window(connection: PoolConnectionProxy, payment_id: int, window: ConfirmWindow) -> None:
    await connection.execute("UPDATE payments SET confirm_deadline = $2 WHERE id = $1", payment_id, window.deadline)
    await connection.execute(
        "UPDATE payment_txs SET answered_at = $2, refusals = $3 WHERE payment_id = $1", payment_id, window.answered_at, window.refusals
    )


async def forget_refusals(connection: PoolConnectionProxy, payment_id: int) -> None:
    await connection.execute("UPDATE payment_txs SET refusals = 0 WHERE payment_id = $1", payment_id)


async def save_tx_state(connection: PoolConnectionProxy, payment_id: int, state: TxState) -> None:
    await connection.execute(
        "UPDATE payment_txs SET state = $2, confirmations = $3 WHERE payment_id = $1", payment_id, state.kind, state.confirmations
    )


async def save_answered_state(connection: PoolConnectionProxy, payment_id: int, state: TxState, answered_at: datetime) -> None:
    await save_tx_state(connection, payment_id, state)
    await connection.execute("UPDATE payment_txs SET answered_at = $2 WHERE payment_id = $1", payment_id, answered_at)


async def read_main_payment(connection: PoolConnectionProxy, swap_id: UUID) -> MainPayment | None:
    record = await connection.fetchrow(
        """
        SELECT payments.kind, payment_txs.amount, coalesce(payment_txs.confirmations, 0) AS confirmations,
            CASE WHEN payments.status = $2 THEN payment_txs.tx_hash END AS confirmed_tx_hash
        FROM payments JOIN deposits ON deposits.id = payments.deposit_id LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id
        WHERE deposits.swap_id = $1 AND deposits.is_main
        """,
        swap_id,
        PaymentStatus.CONFIRMED,
    )

    if record is None:
        return None

    return MainPayment(PaymentKind(record["kind"]), record["amount"], record["confirmations"], record["confirmed_tx_hash"])
