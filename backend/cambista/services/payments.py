import logging
from typing import TYPE_CHECKING

from cambista.chains.base import AmountBelowFeeError, RejectedError, Transfer, TxKind, TxState
from cambista.db.chain_state import lock_chain_state
from cambista.db.events import add_event
from cambista.db.payments import (
    insert_tx,
    lock_payment,
    read_last_tx_ids,
    read_ledger,
    read_tx_confirmations,
    save_payment_status,
    save_tx_state,
)
from cambista.db.steps import save_step
from cambista.db.swaps import lock_swap
from cambista.domain.events import ConfirmedTransfer, EventType, NewEvent, confirmations_event
from cambista.domain.flow import complete_refund, complete_swap, confirm_further_refund, fail_refund_below_fee, leave_further_deposit
from cambista.domain.payment import PaymentKind, PaymentStatus

if TYPE_CHECKING:
    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import SignedTx
    from cambista.db.payments import Ledger, SentPayment
    from cambista.domain.payment import Payment
    from cambista.domain.swap import Swap
    from cambista.services.network_context import NetworkContext

logger = logging.getLogger(__name__)

SENT_EVENT = {PaymentKind.PAYOUT: EventType.PAYOUT_SENT, PaymentKind.REFUND: EventType.REFUND_SENT}
CONFIRMED_TRANSFER = {PaymentKind.PAYOUT: ConfirmedTransfer.PAYOUT, PaymentKind.REFUND: ConfirmedTransfer.REFUND}
COMPLETION = {PaymentKind.PAYOUT: complete_swap, PaymentKind.REFUND: complete_refund}


class Payments:
    def __init__(self, context: NetworkContext) -> None:
        self._context = context

    async def run_once(self) -> None:
        async with self._context.database.connection() as connection, connection.transaction(isolation="repeatable_read", readonly=True):
            ledger = await read_ledger(connection, self._context.asset)

        busy: set[int | None] = set()

        for sent in ledger.sent:
            try:
                state = await self._follow(sent)
            except Exception:
                logger.exception("The %s payment %s was not checked and will be tried again", self._context.asset, sent.payment.id)
                busy.add(sent.payment.from_index)
            else:
                if state.kind in {TxKind.UNKNOWN, TxKind.PENDING} and state.confirmations == 0:
                    busy.add(sent.payment.from_index)

        await self._send_next(ledger, busy)

    async def _follow(self, sent: SentPayment) -> TxState:
        state = await self._context.answer(self._context.network.tx_state(sent.tx))

        if state.kind in {TxKind.UNKNOWN, TxKind.PENDING}:
            await self._broadcast(sent.tx)
        elif state.kind is not TxKind.CONFIRMED:
            logger.error("The %s payment %s is %s, so nothing more is sent for it", self._context.asset, sent.payment.id, state.kind)

        await self._record(sent.payment, state)

        return state

    async def _record(self, payment: Payment, state: TxState) -> None:
        async with self._context.database.connection() as connection, connection.transaction():
            swap = await lock_swap(connection, payment.swap_id)

            if await lock_payment(connection, payment.id) is not PaymentStatus.SENT:
                return

            known = await read_tx_confirmations(connection, payment.id) or 0
            counted = max(state.confirmations, known)
            await save_tx_state(connection, payment.id, TxState(state.kind, counted))

            if state.kind is TxKind.CONFIRMED:
                await save_payment_status(connection, payment.id, PaymentStatus.CONFIRMED)
                completion = COMPLETION[payment.kind] if payment.is_main else confirm_further_refund
                await save_step(connection, completion(self._context.offer, swap), self._context.clock())
            elif counted > known:
                await add_event(connection, swap.id, self._confirmations(payment, counted), self._context.clock())

    async def _send_next(self, ledger: Ledger, busy: set[int | None]) -> None:
        for payment in ledger.queued:
            if payment.from_index in busy:
                continue

            try:
                tx = await self._context.answer(self._context.network.sign(Transfer(payment.from_index, payment.to_address, payment.amount)))
            except (AmountBelowFeeError, RejectedError) as error:
                await self._leave_unsigned(payment, error)
                continue
            except Exception:
                logger.exception("The %s payment %s was not signed and will be tried again", self._context.asset, payment.id)
                busy.add(payment.from_index)
                continue

            busy.add(payment.from_index)

            if await self._save_the_only_tx(payment, tx, ledger.last_tx_ids.get(payment.from_index)):
                await self._broadcast(tx)

    async def _leave_unsigned(self, payment: Payment, error: AmountBelowFeeError | RejectedError) -> None:
        if payment.kind is PaymentKind.REFUND and isinstance(error, AmountBelowFeeError):
            logger.warning("The %s payment %s is smaller than its fee, so nothing is sent for it: %s", self._context.asset, payment.id, error)
            await self._give_up_below_fee(payment)
        else:
            logger.warning("The %s payment %s cannot be signed and will be tried again: %s", self._context.asset, payment.id, error)

    async def _save_the_only_tx(self, payment: Payment, tx: SignedTx, last_tx_id: int | None) -> bool:
        async with self._context.database.connection() as connection, connection.transaction():
            await lock_chain_state(connection, self._context.asset)
            swap = await self._lock_unsent(connection, payment)
            last_tx_ids = await read_last_tx_ids(connection, self._context.asset)

            if swap is None or last_tx_ids.get(payment.from_index) != last_tx_id:
                return False

            await insert_tx(connection, payment.id, tx)
            await save_payment_status(connection, payment.id, PaymentStatus.SENT)
            now = self._context.clock()

            for event in (NewEvent(SENT_EVENT[payment.kind]), self._confirmations(payment, 0)):
                await add_event(connection, swap.id, event, now)

        return True

    async def _give_up_below_fee(self, payment: Payment) -> None:
        async with self._context.database.connection() as connection, connection.transaction():
            swap = await self._lock_unsent(connection, payment)

            if swap is not None:
                await save_payment_status(connection, payment.id, PaymentStatus.FAILED)
                step = fail_refund_below_fee(swap) if payment.is_main else leave_further_deposit(swap)
                await save_step(connection, step, self._context.clock())

    async def _lock_unsent(self, connection: PoolConnectionProxy, payment: Payment) -> Swap | None:
        swap = await lock_swap(connection, payment.swap_id)
        is_queued = await lock_payment(connection, payment.id) is PaymentStatus.QUEUED
        has_tx = await read_tx_confirmations(connection, payment.id) is not None

        return swap if payment.is_due(swap.status) and is_queued and not has_tx else None

    async def _broadcast(self, tx: SignedTx) -> None:
        try:
            await self._context.answer(self._context.network.broadcast(tx))
        except RejectedError as error:
            logger.info("The %s network refused %s, so the next pass asks what happened to it: %s", self._context.asset, tx.tx_hash, error)

    def _confirmations(self, payment: Payment, count: int) -> NewEvent:
        return confirmations_event(CONFIRMED_TRANSFER[payment.kind], count, self._context.required_confirmations)
