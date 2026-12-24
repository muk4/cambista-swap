import logging
from typing import TYPE_CHECKING

from cambista.chains.base import TxKind, TxState
from cambista.db.chain_state import lock_chain_state, save_cursor
from cambista.db.deposits import (
    UNSETTLED_STATUSES,
    insert_deposit,
    is_awaiting_its_refund,
    read_deposits_to_confirm,
    read_main_deposit,
    save_deposit_state,
)
from cambista.db.events import add_event
from cambista.db.payments import insert_payout, insert_refund
from cambista.db.prices import read_prices
from cambista.db.steps import save_step
from cambista.db.swaps import lock_swap, read_overdue_swaps, read_watched_addresses, set_missing_watch_deadlines
from cambista.domain.events import ConfirmedTransfer, confirmations_event
from cambista.domain.flow import (
    confirm_deposit,
    confirm_deposit_to_refund,
    detect_deposit,
    detect_further_deposit,
    expire,
    refund_wrong_amount,
)
from cambista.domain.swap import FURTHER_REFUND_STATUSES, SwapStatus
from cambista.services.swap_addresses import SwapAddresses

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime, timedelta
    from uuid import UUID

    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import Deposit
    from cambista.db.deposits import SavedDeposit
    from cambista.domain.swap import Swap
    from cambista.services.network_context import NetworkContext

logger = logging.getLogger(__name__)


class Deposits:
    def __init__(self, context: NetworkContext, watch_window: timedelta) -> None:
        self._context = context
        self._watch_window = watch_window

    async def run_once(self) -> None:
        await self._find()

        async with self._context.database.connection() as connection:
            waiting = await read_deposits_to_confirm(connection, self._context.asset)

        for deposit in waiting:
            try:
                await self._check(deposit)
            except Exception:
                logger.exception("The %s deposit of swap %s was not checked and will be tried again", self._context.asset, deposit.swap_id)

    async def _find(self) -> None:
        read_started = self._context.clock()

        async with self._context.database.connection() as connection, connection.transaction():
            cursor = await lock_chain_state(connection, self._context.asset)
            await set_missing_watch_deadlines(connection, self._context.asset, read_started + self._watch_window)
            watched = await read_watched_addresses(connection, self._context.asset)

        reading = await self._context.answer(self._context.network.find_deposits(SwapAddresses(self._context, watched.keys()), cursor))

        async with self._context.database.connection() as connection, connection.transaction():
            is_cursor_unchanged = await lock_chain_state(connection, self._context.asset) == cursor

            for deposit in reading.deposits:
                if deposit.amount > 0:
                    await self._accept(connection, watched[deposit.address], deposit)

            watched_now = await read_watched_addresses(connection, self._context.asset)

            if is_cursor_unchanged and watched_now.keys() <= watched.keys():
                read_through = read_started if reading.is_complete else None
                await save_cursor(connection, self._context.asset, reading.cursor, read_through)

            if reading.is_complete:
                await self._close_overdue(connection, watched.values(), read_started)

    async def _accept(self, connection: PoolConnectionProxy, swap_id: UUID, deposit: Deposit) -> None:
        swap = await lock_swap(connection, swap_id)
        is_first = await read_main_deposit(connection, swap_id) is None
        now = self._context.clock()
        is_new = await insert_deposit(connection, swap_id, deposit, is_main=is_first, at=now)

        if not is_new:
            return

        step = detect_deposit(self._context.offer, swap, deposit.amount) if is_first else detect_further_deposit(swap, deposit.amount)
        await save_step(connection, step, now)

    async def _close_overdue(self, connection: PoolConnectionProxy, read_swaps: Collection[UUID], read_started: datetime) -> None:
        for swap_id in await read_overdue_swaps(connection, read_swaps, read_started):
            swap = await lock_swap(connection, swap_id)

            if swap.status is SwapStatus.WAITING_DEPOSIT:
                now = self._context.clock()
                await save_step(connection, expire(swap, now + self._watch_window), now)

    async def _check(self, asked: SavedDeposit) -> None:
        state = await self._context.answer(self._context.network.deposit_state(asked.deposit))

        async with self._context.database.connection() as connection, connection.transaction():
            swap = await lock_swap(connection, asked.swap_id)

            if asked.is_main:
                await self._count_confirmations(connection, swap, asked.id, state)
            else:
                await self._refund_further(connection, swap, asked, state)

    async def _count_confirmations(self, connection: PoolConnectionProxy, swap: Swap, asked_id: int, state: TxState) -> None:
        main_deposit = await read_main_deposit(connection, swap.id)

        if swap.status not in UNSETTLED_STATUSES or main_deposit is None or main_deposit.id != asked_id:
            return

        if main_deposit.state.kind is TxKind.CONFIRMED:
            return

        if swap.status is SwapStatus.WAITING_DEPOSIT:
            step = refund_wrong_amount(self._context.offer, swap)
            await save_step(connection, step, self._context.clock())
            swap = step.swap

        counted = max(state.confirmations, main_deposit.state.confirmations)
        await save_deposit_state(connection, main_deposit.id, TxState(state.kind, counted))

        if state.kind is TxKind.CONFIRMED:
            await self._settle(connection, swap, main_deposit)
        elif counted > main_deposit.state.confirmations:
            event = confirmations_event(ConfirmedTransfer.DEPOSIT, counted, self._context.required_confirmations)
            await add_event(connection, swap.id, event, self._context.clock())

    async def _refund_further(self, connection: PoolConnectionProxy, swap: Swap, asked: SavedDeposit, state: TxState) -> None:
        if swap.status not in FURTHER_REFUND_STATUSES or not await is_awaiting_its_refund(connection, asked.id):
            return

        await save_deposit_state(connection, asked.id, state)

        if state.kind is TxKind.CONFIRMED:
            await insert_refund(connection, swap, asked.id, asked.deposit.amount)

    async def _settle(self, connection: PoolConnectionProxy, swap: Swap, main_deposit: SavedDeposit) -> None:
        received = main_deposit.deposit.amount

        if swap.status is SwapStatus.REFUNDING:
            await save_step(connection, confirm_deposit_to_refund(self._context.offer, swap), self._context.clock())
            await insert_refund(connection, swap, main_deposit.id, received)
        else:
            step = confirm_deposit(self._context.offer, await read_prices(connection), swap, received)
            await save_step(connection, step, self._context.clock())
            await insert_payout(connection, step.swap, main_deposit.id)
