import logging
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.chains.base import OPEN_KINDS, AmountBelowFeeError, RejectedError, Transfer, TxKind, TxState
from cambista.db.chain_state import lock_chain_state, read_down_networks
from cambista.db.collections import is_nothing_owed
from cambista.db.events import add_event
from cambista.db.payments import (
    UnsavableTxError,
    forget_refusals,
    insert_tx,
    lock_payment,
    read_confirm_window,
    read_last_txs,
    read_ledger,
    read_tx_confirmations,
    save_answered_state,
    save_confirm_window,
    save_payment_status,
    save_retry,
    save_tx_state,
)
from cambista.db.steps import save_step
from cambista.db.swaps import lock_swap
from cambista.domain.confirm_window import after_answer, is_over
from cambista.domain.events import ConfirmedTransfer, EventType, NewEvent, confirmations_event, retry_event
from cambista.domain.flow import (
    complete_refund,
    complete_swap,
    confirm_further_refund,
    fail_payment,
    fail_refund_below_fee,
    give_up_further_refund,
    leave_further_deposit,
)
from cambista.domain.health import HealthCode
from cambista.domain.payment import UNSENT_STATUSES, PaymentKind, PaymentStatus
from cambista.domain.swap import SwapStatus
from cambista.services.network_context import NO_ANSWER

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import SignedTx
    from cambista.db.payments import LastTx, Ledger, SentPayment
    from cambista.domain.collection import CollectionLimits
    from cambista.domain.deposit_limits import DepositLimits
    from cambista.domain.payment import Payment
    from cambista.domain.payment_limits import PaymentLimits
    from cambista.domain.swap import Swap
    from cambista.services.network_context import NetworkContext

logger = logging.getLogger(__name__)

ONE_A_PASS = (PaymentKind.FAUCET, PaymentKind.EXAMPLE_DEPOSIT)

SENT_EVENT = {PaymentKind.PAYOUT: EventType.PAYOUT_SENT, PaymentKind.REFUND: EventType.REFUND_SENT}
CONFIRMED_TRANSFER = {
    PaymentKind.PAYOUT: ConfirmedTransfer.PAYOUT,
    PaymentKind.REFUND: ConfirmedTransfer.REFUND,
    PaymentKind.EXAMPLE_DEPOSIT: ConfirmedTransfer.DEPOSIT,
}
COMPLETION = {PaymentKind.PAYOUT: complete_swap, PaymentKind.REFUND: complete_refund}


def _may_wait_for_a_block(state: TxState) -> bool:
    return state.kind in OPEN_KINDS and state.confirmations == 0


def _with_one_of_each_a_pass(ready: list[Payment]) -> list[Payment]:
    later_ones = [payment for kind in ONE_A_PASS for payment in [one for one in ready if one.kind is kind][1:]]

    return [payment for payment in ready if payment not in later_ones]


class Payments:
    def __init__(self, context: NetworkContext, limits: PaymentLimits, collection_limits: CollectionLimits, deposit_limits: DepositLimits) -> None:
        self._context = context
        self._limits = limits
        self._collection_limits = collection_limits
        self._deposit_limits = deposit_limits
        self._unanswered_since: dict[int, datetime] = {}

    async def run_once(self) -> None:
        async with self._context.database.connection() as connection, connection.transaction(isolation="repeatable_read", readonly=True):
            is_down = await self._is_down(connection)
            ledger = await read_ledger(connection, self._context.asset, self._context.clock(), self._deposit_limits, self._limits.recent_payouts)

        self._forget_payments_other_than(ledger)
        collections = ledger.part(collections=True)
        busy = {sent.payment.from_index for sent in (*collections.sent, *collections.given_up)}

        if await self._handle(ledger.part(collections=False), busy, is_down=is_down):
            due = replace(collections, given_up=[*filter(self._is_time_to_look, collections.given_up)])
            await self._handle(due, busy, is_down=is_down)

    def _is_time_to_look(self, sent: SentPayment) -> bool:
        wait = timedelta(seconds=self._collection_limits.given_up_check_seconds)

        return sent.answered_at is None or sent.answered_at + wait <= self._context.clock()

    async def _handle(self, ledger: Ledger, busy: set[int | None], *, is_down: bool) -> bool:
        for follow, payments in ((self._follow, ledger.sent), (self._watch_given_up, ledger.given_up)):
            for sent in payments:
                try:
                    state = await follow(sent)
                except Exception as error:
                    logger.exception("The %s payment %s was not checked and will be tried again", self._context.asset, sent.payment.id)
                    busy.add(sent.payment.from_index)
                    await self._note_failure(sent.payment, error)
                else:
                    self._unanswered_since.pop(sent.payment.id, None)

                    if _may_wait_for_a_block(state):
                        busy.add(sent.payment.from_index)

        return not is_down and await self._send_ready(ledger, busy)

    async def _is_down(self, connection: PoolConnectionProxy) -> bool:
        return self._context.asset in await read_down_networks(connection)

    async def _follow(self, sent: SentPayment) -> TxState:
        state, is_open = await self._ask(sent, was_refused=False)

        if not is_open:
            return state

        was_refused = not await self._broadcast(sent.tx)

        if was_refused and state.kind is TxKind.UNKNOWN:
            state, _ = await self._ask(sent, was_refused=True)
        elif sent.refusals > 0 and not was_refused:
            async with self._context.database.connection() as connection:
                await forget_refusals(connection, sent.payment.id)

        return state

    async def _ask(self, sent: SentPayment, *, was_refused: bool) -> tuple[TxState, bool]:
        asked_at = self._context.clock()
        state = await self._context.answer(self._context.network.tx_state(sent.tx))

        return state, await self._record(sent.payment, state, asked_at, was_refused=was_refused)

    async def _record(self, payment: Payment, state: TxState, asked_at: datetime, *, was_refused: bool) -> bool:
        async with self._context.database.connection() as connection, connection.transaction():
            swap = await self._lock_swap_of(connection, payment)

            if (await lock_payment(connection, payment.id)).status is not PaymentStatus.SENT:
                return False

            known = await read_tx_confirmations(connection, payment.id) or 0
            counted = max(state.confirmations, known)
            await save_tx_state(connection, payment.id, TxState(state.kind, counted))

            if state.kind is TxKind.CONFIRMED:
                await save_answered_state(connection, payment.id, TxState(state.kind, counted), self._context.clock())
                await save_payment_status(connection, payment.id, PaymentStatus.CONFIRMED)

                if swap and payment.settles_its_swap:
                    completion = COMPLETION[payment.kind] if payment.is_main else confirm_further_refund
                    await save_step(connection, completion(self._context.offer, swap), self._context.clock())

                return False

            if state.kind in OPEN_KINDS:
                if swap and counted > known and payment.settles_its_swap:
                    await add_event(connection, swap.id, self._confirmations(payment, counted), self._context.clock())

                is_refused = was_refused and state.kind is TxKind.UNKNOWN and counted == 0

                if not await self._is_time_up(connection, payment, state, asked_at, is_refused=is_refused):
                    return True

            await save_tx_state(connection, payment.id, state)
            await self._give_up(connection, payment, swap, f"its transaction is {state.kind}", may_go_through=state.kind in OPEN_KINDS)

        return False

    async def _is_time_up(self, connection: PoolConnectionProxy, payment: Payment, state: TxState, asked_at: datetime, *, is_refused: bool) -> bool:
        if await self._is_down(connection):
            return False

        saved = await read_confirm_window(connection, payment.id)
        window = after_answer(self._limits, saved, asked_at, is_in_block=state.confirmations > 0)

        if is_refused:
            window = replace(window, refusals=window.refusals + 1)
        elif state.kind is not TxKind.UNKNOWN:
            window = replace(window, refusals=0)

        await save_confirm_window(connection, payment.id, window)

        return is_over(self._limits, window, asked_at)

    async def _watch_given_up(self, sent: SentPayment) -> TxState:
        state = await self._context.answer(self._context.network.tx_state(sent.tx))

        async with self._context.database.connection() as connection, connection.transaction():
            await save_answered_state(connection, sent.payment.id, state, self._context.clock())

        if state.kind is TxKind.CONFIRMED:
            logger.error("The %s payment %s went through after it was given up, do not pay it again", self._context.asset, sent.payment.id)

        return state

    async def _send_ready(self, ledger: Ledger, busy: set[int | None]) -> bool:
        for payment in _with_one_of_each_a_pass(ledger.ready):
            if payment.from_index in busy:
                continue

            last_tx = ledger.last_txs.get(payment.from_index)
            transfer = Transfer(
                payment.from_index,
                payment.to_address,
                payment.amount,
                after=last_tx and last_tx.chain_data,
                deposit=payment.deposit_hash,
                recent=ledger.recent_payouts if payment.from_index is None else (),
            )

            try:
                tx = await self._context.answer(self._context.network.sign(transfer))
            except (AmountBelowFeeError, RejectedError) as error:
                self._unanswered_since.pop(payment.id, None)
                await self._leave_unsigned(payment, error)
                continue
            except Exception as error:  # noqa: BLE001 - one payment that breaks must not stop the others
                if not await self._is_network_up():
                    logger.warning("The %s network does not answer, so signing waits until it does: %r", self._context.asset, error)
                    await self._note_unanswered(payment)
                    await self._context.note_unhandled(error)

                    return False

                await self._leave_broken(payment, error)
                await self._note_failure(payment, error)
                continue

            self._unanswered_since.pop(payment.id, None)

            if await self._save_and_send(payment, tx, last_tx):
                busy.add(payment.from_index)

        return True

    async def _save_and_send(self, payment: Payment, tx: SignedTx, last_tx: LastTx | None) -> bool:
        try:
            is_saved = await self._save_the_only_tx(payment, tx, last_tx)
        except UnsavableTxError as error:
            logger.exception("The transaction of the %s payment %s cannot be saved, so it is not sent", self._context.asset, payment.id)
            await self._context.note_unhandled(error)
            await self._count_failed_signing(payment)

            return False

        if is_saved:
            await self._broadcast(tx)

        return True

    def _forget_payments_other_than(self, ledger: Ledger) -> None:
        waiting = {sent.payment.id for sent in (*ledger.sent, *ledger.given_up)} | {payment.id for payment in ledger.ready}
        self._unanswered_since = {payment_id: since for payment_id, since in self._unanswered_since.items() if payment_id in waiting}

    async def _note_failure(self, payment: Payment, error: Exception) -> None:
        if isinstance(error, NO_ANSWER):
            await self._note_unanswered(payment)
        else:
            await self._context.note_unhandled(error)

    async def _note_unanswered(self, payment: Payment) -> None:
        now = self._context.clock()
        since = self._unanswered_since.setdefault(payment.id, now)

        if now - since >= timedelta(seconds=self._limits.unanswered_seconds):
            await self._context.journal.note(HealthCode.PROVIDER_DOWN, self._context.asset)

    async def _is_network_up(self) -> bool:
        try:
            await self._context.answer(self._context.network.check_testnet())
        except Exception as error:  # noqa: BLE001 - any failure to answer means the network is down
            logger.info("The %s network did not pass its check: %r", self._context.asset, error)
            await self._context.note_unhandled(error)

            return False

        return True

    async def _leave_unsigned(self, payment: Payment, error: AmountBelowFeeError | RejectedError) -> None:
        if payment.kind is PaymentKind.REFUND and isinstance(error, AmountBelowFeeError):
            logger.warning("The %s payment %s is smaller than its fee, so nothing is sent for it: %s", self._context.asset, payment.id, error)
            await self._give_up_below_fee(payment)
        else:
            logger.warning("The %s payment %s cannot be signed: %s", self._context.asset, payment.id, error)
            await self._count_failed_signing(payment)

    async def _leave_broken(self, payment: Payment, error: Exception) -> None:
        if isinstance(error, NO_ANSWER) and payment.settles_its_swap:
            logger.warning("The %s payment %s was not signed and will be tried again: %r", self._context.asset, payment.id, error)
        else:
            logger.error("The %s payment %s was not signed", self._context.asset, payment.id, exc_info=error)
            await self._count_failed_signing(payment)

    async def _count_failed_signing(self, payment: Payment) -> None:
        waits = self._limits.retry_waits_seconds

        async with self._context.database.connection() as connection, connection.transaction():
            is_unsent, swap = await self._lock_unsent(connection, payment)

            if not is_unsent:
                return

            await self._note_retry(connection, payment)

            if payment.attempts < len(waits):
                next_attempt_at = self._context.clock() + timedelta(seconds=waits[payment.attempts])
                await save_retry(connection, payment.id, payment.attempts + 1, next_attempt_at)
            else:
                await self._give_up(connection, payment, swap, "no transaction could be made for it")

    async def _give_up(
        self, connection: PoolConnectionProxy, payment: Payment, swap: Swap | None, reason: str, *, may_go_through: bool = False
    ) -> None:
        logger.error("The %s payment %s failed because %s, so nothing more is sent for it", self._context.asset, payment.id, reason)
        await save_payment_status(connection, payment.id, PaymentStatus.FAILED)

        if swap and payment.settles_its_swap:
            step = fail_payment(swap, CONFIRMED_TRANSFER[payment.kind]) if payment.is_main else give_up_further_refund(swap)
            await save_step(connection, step, self._context.clock())
        elif swap and payment.kind is PaymentKind.EXAMPLE_DEPOSIT and swap.status is SwapStatus.WAITING_DEPOSIT and not may_go_through:
            await save_step(connection, fail_payment(swap, CONFIRMED_TRANSFER[payment.kind]), self._context.clock())

    async def _note_retry(self, connection: PoolConnectionProxy, payment: Payment) -> None:
        if payment.swap_id and payment.attempts > 0 and not payment.is_collection:
            event = retry_event(CONFIRMED_TRANSFER[payment.kind], payment.attempts, len(self._limits.retry_waits_seconds))
            await add_event(connection, payment.swap_id, event, self._context.clock())

    async def _save_the_only_tx(self, payment: Payment, tx: SignedTx, last_tx: LastTx | None) -> bool:
        async with self._context.database.connection() as connection, connection.transaction():
            await lock_chain_state(connection, self._context.asset)
            is_unsent, swap = await self._lock_unsent(connection, payment)
            last_txs = await read_last_txs(connection, self._context.asset, [payment.from_index])

            if not is_unsent or last_txs.get(payment.from_index) != last_tx:
                return False

            await insert_tx(connection, payment.id, tx)
            await self._note_retry(connection, payment)
            await save_payment_status(connection, payment.id, PaymentStatus.SENT)

            if swap and payment.settles_its_swap:
                for event in (NewEvent(SENT_EVENT[payment.kind]), self._confirmations(payment, 0)):
                    await add_event(connection, swap.id, event, self._context.clock())

        return True

    async def _give_up_below_fee(self, payment: Payment) -> None:
        async with self._context.database.connection() as connection, connection.transaction():
            is_unsent, swap = await self._lock_unsent(connection, payment)

            if is_unsent and swap:
                await self._note_retry(connection, payment)
                await save_payment_status(connection, payment.id, PaymentStatus.FAILED)
                step = fail_refund_below_fee(swap) if payment.is_main else leave_further_deposit(swap)
                await save_step(connection, step, self._context.clock())

    async def _lock_swap_of(self, connection: PoolConnectionProxy, payment: Payment) -> Swap | None:
        return None if payment.swap_id is None else await lock_swap(connection, payment.swap_id)

    async def _lock_unsent(self, connection: PoolConnectionProxy, payment: Payment) -> tuple[bool, Swap | None]:
        swap = await self._lock_swap_of(connection, payment)
        progress = await lock_payment(connection, payment.id)
        is_unsent = progress.status in UNSENT_STATUSES and progress.attempts == payment.attempts
        has_tx = await read_tx_confirmations(connection, payment.id) is not None

        if swap and payment.is_collection and not await is_nothing_owed(connection, swap.id, self._context.clock(), self._deposit_limits):
            return False, swap

        return payment.is_due(swap and swap.status) and is_unsent and not has_tx, swap

    async def _broadcast(self, tx: SignedTx) -> bool:
        try:
            await self._context.answer(self._context.network.broadcast(tx))
        except RejectedError as error:
            logger.info("The %s network refused %s, so it is asked what happened to it: %s", self._context.asset, tx.tx_hash, error)

            return False

        return True

    def _confirmations(self, payment: Payment, count: int) -> NewEvent:
        return confirmations_event(CONFIRMED_TRANSFER[payment.kind], count, self._context.required_confirmations)
