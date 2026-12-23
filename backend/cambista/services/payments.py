import logging
from typing import TYPE_CHECKING

from cambista.chains.base import RejectedError, Transfer, TxKind, TxState
from cambista.db.chain_state import lock_chain_state
from cambista.db.events import add_event
from cambista.db.payments import insert_tx, lock_payment, read_last_tx_id, read_ledger, read_tx_confirmations, save_payment_status, save_tx_state
from cambista.db.steps import save_step
from cambista.db.swaps import lock_swap
from cambista.domain.events import ConfirmedTransfer, EventType, NewEvent, confirmations_event
from cambista.domain.flow import complete_swap
from cambista.domain.payment import PaymentStatus
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from cambista.chains.base import SignedTx
    from cambista.db.payments import Ledger, SentPayment
    from cambista.domain.payment import Payment
    from cambista.services.network_context import NetworkContext

logger = logging.getLogger(__name__)


class Payments:
    def __init__(self, context: NetworkContext) -> None:
        self._context = context

    async def run_once(self) -> None:
        async with self._context.database.connection() as connection, connection.transaction(isolation="repeatable_read", readonly=True):
            ledger = await read_ledger(connection, self._context.asset)

        is_anything_outside_a_block = False

        for sent in ledger.sent:
            try:
                state = await self._follow(sent)
            except Exception:
                logger.exception("The %s payment %s was not checked and will be tried again", self._context.asset, sent.payment.id)
                is_anything_outside_a_block = True
            else:
                is_anything_outside_a_block |= state.kind in {TxKind.UNKNOWN, TxKind.PENDING} and state.confirmations == 0

        if not is_anything_outside_a_block:
            await self._send_next(ledger)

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
                await save_step(connection, complete_swap(self._context.offer, swap), self._context.clock())
            elif counted > known:
                await add_event(connection, swap.id, self._confirmations(counted), self._context.clock())

    async def _send_next(self, ledger: Ledger) -> None:
        for payment in ledger.queued:
            try:
                tx = await self._context.answer(self._context.network.sign(Transfer(payment.to_address, payment.amount)))
            except RejectedError as error:
                logger.warning("The %s payment %s cannot be signed and will be tried again: %s", self._context.asset, payment.id, error)
                continue

            if await self._save_the_only_tx(payment, tx, ledger.last_tx_id):
                await self._broadcast(tx)

            return

    async def _save_the_only_tx(self, payment: Payment, tx: SignedTx, last_tx_id: int | None) -> bool:
        async with self._context.database.connection() as connection, connection.transaction():
            await lock_chain_state(connection, self._context.asset)
            swap = await lock_swap(connection, payment.swap_id)
            is_queued = await lock_payment(connection, payment.id) is PaymentStatus.QUEUED
            has_tx = await read_tx_confirmations(connection, payment.id) is not None
            has_another_been_signed = await read_last_tx_id(connection, self._context.asset) != last_tx_id

            if swap.status is not SwapStatus.PAYING_OUT or not is_queued or has_tx or has_another_been_signed:
                return False

            await insert_tx(connection, payment.id, tx)
            await save_payment_status(connection, payment.id, PaymentStatus.SENT)
            now = self._context.clock()

            for event in (NewEvent(EventType.PAYOUT_SENT), self._confirmations(0)):
                await add_event(connection, swap.id, event, now)

        return True

    async def _broadcast(self, tx: SignedTx) -> None:
        try:
            await self._context.answer(self._context.network.broadcast(tx))
        except RejectedError as error:
            logger.info("The %s network refused %s, so the next pass asks what happened to it: %s", self._context.asset, tx.tx_hash, error)

    def _confirmations(self, count: int) -> NewEvent:
        return confirmations_event(ConfirmedTransfer.PAYOUT, count, self._context.required_confirmations)
