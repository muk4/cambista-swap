import logging
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.chains.base import FOUND_KINDS, TxKind, TxState
from cambista.db.chain_state import lock_chain_state, save_cursor
from cambista.db.deposits import (
    hand_over_the_main_place,
    insert_deposit,
    read_deposits_to_confirm,
    read_main_deposit,
    read_swaps_at_the_limit,
    read_unpaid_deposits,
    save_deposit_answer,
)
from cambista.db.events import add_event
from cambista.db.payments import insert_payout, insert_refund
from cambista.db.prices import read_prices
from cambista.db.steps import save_step
from cambista.db.swaps import lock_swap, read_overdue_swaps, read_watched_addresses, set_missing_watch_deadlines
from cambista.db.unread_addresses import forget_unread, mark_unread, read_unread
from cambista.domain.confirm_window import ConfirmWindow, without_silence
from cambista.domain.events import ConfirmedTransfer, confirmations_event
from cambista.domain.flow import (
    accept_main_deposit,
    confirm_deposit,
    confirm_deposit_to_refund,
    detect_deposit,
    detect_further_deposit,
    expire,
    fail_unconfirmed_deposit,
    refund_wrong_amount,
    stop_returning_deposits,
)
from cambista.domain.health import HealthCode
from cambista.domain.swap import FURTHER_REFUND_STATUSES, UNSETTLED_STATUSES, SwapStatus
from cambista.services.network_context import NO_ANSWER
from cambista.services.swap_addresses import SwapAddresses

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime
    from uuid import UUID

    from asyncpg.pool import PoolConnectionProxy

    from cambista.chains.base import Cursor, Deposit, Reading
    from cambista.db.deposits import SavedDeposit
    from cambista.domain.deposit_limits import DepositLimits
    from cambista.domain.swap import Swap
    from cambista.services.network_context import NetworkContext
    from cambista.services.outages import Outages

logger = logging.getLogger(__name__)

GONE_KINDS = {TxKind.UNKNOWN, TxKind.DEAD}


def known_gone_since(deposit: SavedDeposit) -> datetime | None:
    return deposit.gone_since if deposit.state.kind in GONE_KINDS else None


def by_swap(deposits: Sequence[Deposit], watched: Mapping[str, UUID]) -> dict[UUID, list[Deposit]]:
    found: defaultdict[UUID, list[Deposit]] = defaultdict(list)

    for deposit in deposits:
        if deposit.amount > 0:
            found[watched[deposit.address]].append(deposit)

    return found


@dataclass(frozen=True)
class FinishedRead:
    started_at: datetime
    through: datetime
    is_complete: bool
    is_current: bool
    unread: frozenset[UUID]

    def of_swap(self, swap_id: UUID) -> FinishedRead:
        return replace(self, is_complete=self.is_complete and swap_id not in self.unread)


@dataclass(frozen=True)
class Answers:
    unpaid: Sequence[SavedDeposit]
    states: Mapping[int, TxState]
    read: FinishedRead
    gone_after: timedelta

    @property
    def are_all_in(self) -> bool:
        return self.read.is_complete and all(self._is_final(deposit) for deposit in self.unpaid)

    def is_in_doubt(self, deposit: SavedDeposit) -> bool:
        if self.states[deposit.id].kind is not TxKind.UNKNOWN:
            return False

        gone_since = known_gone_since(deposit)

        return gone_since is None or self.read.started_at < gone_since + self.gone_after

    def _is_final(self, deposit: SavedDeposit) -> bool:
        if deposit.id not in self.states or self.is_in_doubt(deposit):
            return False

        return deposit.window is not None or self.states[deposit.id].kind not in GONE_KINDS

    def successor(self, main: SavedDeposit) -> SavedDeposit | None:
        if self.states[main.id].kind not in GONE_KINDS:
            return None

        kinds = {deposit.id: self.states[deposit.id].kind for deposit in self.unpaid if deposit.id in self.states}
        later = [deposit for deposit in self.unpaid if deposit.id > main.id and kinds.get(deposit.id) in FOUND_KINDS]
        returned = [deposit for deposit in self.unpaid if deposit.id < main.id and kinds.get(deposit.id) is TxKind.CONFIRMED]

        return next(iter([*later, *returned]), None)


class Deposits:
    def __init__(self, context: NetworkContext, watch_window: timedelta, limits: DepositLimits, outages: Outages) -> None:
        self._context = context
        self._watch_window = watch_window
        self._limits = limits
        self._outages = outages

    async def run_once(self) -> bool:
        read = await self._find()

        if not read.is_current:
            return False

        lost_before = read.started_at - timedelta(seconds=self._limits.lost_check_seconds)
        deposits_of: defaultdict[UUID, list[SavedDeposit]] = defaultdict(list)

        async with self._context.database.connection() as connection:
            for deposit in await read_deposits_to_confirm(
                connection, self._context.asset, read.started_at, lost_before, self._limits.further_deposits
            ):
                deposits_of[deposit.swap_id].append(deposit)

        for swap_id, deposits in sorted(deposits_of.items(), key=lambda waiting: len(waiting[1])):
            try:
                await self._check(deposits, read)
            except Exception as error:
                logger.exception("The %s deposits of swap %s were not checked and will be tried again", self._context.asset, swap_id)
                await self._context.note_unhandled(error)

        return True

    async def _find(self) -> FinishedRead:
        read_started = self._context.clock()

        async with self._context.database.connection() as connection, connection.transaction():
            cursor = await lock_chain_state(connection, self._context.asset)
            await set_missing_watch_deadlines(connection, self._context.asset, read_started + self._watch_window)
            watched = await read_watched_addresses(connection, self._context.asset, self._limits)

        reading = await self._read(watched.keys(), cursor)

        through = read_started - timedelta(seconds=reading.age_seconds)
        found = by_swap(reading.deposits, watched)

        async with self._context.database.connection() as connection, connection.transaction():
            is_cursor_unchanged = await lock_chain_state(connection, self._context.asset) == cursor

            for swap_id, deposits in found.items():
                await self._accept(connection, swap_id, deposits)

            await self._stop_returning_at_the_limit(connection, watched.values())
            unread = {watched[address]: read_started - timedelta(seconds=age) for address, age in reading.unread.items()}
            unread_for = await self._follow_unread(connection, unread, read_started) if unread else {}
            watched_now = await read_watched_addresses(connection, self._context.asset, self._limits)

            if is_cursor_unchanged and watched_now.keys() <= watched.keys():
                await save_cursor(connection, self._context.asset, reading.cursor, through if reading.is_complete else None)

            if reading.is_complete:
                followed = frozenset(watched.values()) - unread.keys()
                await forget_unread(connection, followed, through)
                await self._close_overdue(connection, followed, through)

            if reading.is_current:
                await self._outages.end(connection, self._context.asset)

        await self._tell_about_unread(unread_for)
        still_awaited = frozenset(swap_id for swap_id, lasted in unread_for.items() if lasted < self._limits.longest_unread)

        return FinishedRead(read_started, through, reading.is_complete, reading.is_current is not False, still_awaited)

    async def _read(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        try:
            reading = await self._context.answer(self._context.network.find_deposits(SwapAddresses(self._context, addresses), cursor))
        except NO_ANSWER:
            await self._outages.note_silence(self._context.asset)
            raise

        if reading.is_current is False:
            await self._outages.note_silence(self._context.asset)

        for error in reading.failures:
            await self._context.note_unhandled(error)

        return reading

    async def _accept(self, connection: PoolConnectionProxy, swap_id: UUID, deposits: Sequence[Deposit]) -> None:
        swap = await lock_swap(connection, swap_id)

        for deposit in deposits:
            if await read_swaps_at_the_limit(connection, [swap_id], self._limits.further_deposits):
                return

            is_first = swap.status is not SwapStatus.FAILED and await read_main_deposit(connection, swap_id) is None
            now = self._context.clock()

            if await insert_deposit(connection, swap_id, deposit, is_main=is_first, at=now):
                step = detect_deposit(self._context.offer, swap, deposit.amount) if is_first else detect_further_deposit(swap, deposit.amount)
                await save_step(connection, step, now)
                swap = step.swap

    async def _stop_returning_at_the_limit(self, connection: PoolConnectionProxy, watched: Collection[UUID]) -> None:
        for swap_id in await read_swaps_at_the_limit(connection, watched, self._limits.further_deposits):
            swap = await lock_swap(connection, swap_id)

            if not swap.is_deposit_limit_reached:
                logger.warning(
                    "Swap %s got %s further deposits, so later ones stay at %s", swap.id, self._limits.further_deposits, swap.deposit_address
                )
                await save_step(connection, stop_returning_deposits(swap), self._context.clock())

    async def _close_overdue(self, connection: PoolConnectionProxy, read_swaps: Collection[UUID], through: datetime) -> None:
        for swap_id in await read_overdue_swaps(connection, read_swaps, through):
            swap = await lock_swap(connection, swap_id)

            if swap.status is SwapStatus.WAITING_DEPOSIT:
                now = self._context.clock()
                await save_step(connection, expire(swap, now + self._watch_window), now)

    async def _follow_unread(self, connection: PoolConnectionProxy, unread: Mapping[UUID, datetime], at: datetime) -> dict[UUID, timedelta]:
        before = await read_unread(connection, unread)
        await mark_unread(connection, unread, self._limits.longest_unread_break)
        unread_for = await read_unread(connection, unread)
        given_up = [swap_id for swap_id, lasted in unread_for.items() if lasted >= self._limits.longest_unread]

        for swap_id, lasted in unread_for.items():
            if lasted >= self._limits.unread_alarm > before.get(swap_id, timedelta()):
                logger.error("The provider does not tell what the address of swap %s received, so nobody knows whether it was paid", swap_id)

        for swap_id in await read_overdue_swaps(connection, given_up, at):
            logger.error("Swap %s failed, because its deadline passed and its address cannot be read", swap_id)
            step = fail_unconfirmed_deposit(await lock_swap(connection, swap_id), self._limits.longest_unread)
            await save_step(connection, step, self._context.clock())

        return unread_for

    async def _tell_about_unread(self, unread_for: Mapping[UUID, timedelta]) -> None:
        if any(lasted >= self._limits.unread_alarm for lasted in unread_for.values()):
            await self._context.journal.note(HealthCode.PROVIDER_DOWN, self._context.asset)

    async def _check(self, asked: Sequence[SavedDeposit], read: FinishedRead) -> None:
        states = await self._ask(asked)

        async with self._context.database.connection() as connection, connection.transaction():
            swap = await lock_swap(connection, asked[0].swap_id)
            unpaid = await read_unpaid_deposits(connection, swap.id, self._limits.further_deposits)
            answers = Answers(unpaid, states, read.of_swap(swap.id), timedelta(seconds=self._limits.gone_seconds))
            main = next((deposit for deposit in answers.unpaid if deposit.is_main), None)

            if main is not None:
                if swap.status not in UNSETTLED_STATUSES or main.id not in states:
                    return

                if answers.is_in_doubt(main):
                    await self._note_answers(connection, answers)
                    return

                swap, main = await self._replace_if_gone(connection, swap, main, answers.successor(main))
                swap = await self._follow_main(connection, swap, main, answers)

            for deposit in answers.unpaid:
                if deposit.id in states and (main is None or deposit.id != main.id):
                    await self._refund_further(connection, swap, deposit, answers)

    async def _ask(self, deposits: Sequence[SavedDeposit]) -> dict[int, TxState]:
        states: dict[int, TxState] = {}

        for asked in deposits:
            try:
                states[asked.id] = await self._context.answer(self._context.network.deposit_state(asked.deposit))
            except Exception as error:
                logger.exception("The %s deposit %s was not checked and will be tried again", self._context.asset, asked.id)
                await self._context.note_unhandled(error)

        return states

    async def _replace_if_gone(
        self, connection: PoolConnectionProxy, swap: Swap, main: SavedDeposit, successor: SavedDeposit | None
    ) -> tuple[Swap, SavedDeposit]:
        if swap.status is SwapStatus.WAITING_DEPOSIT:
            step = refund_wrong_amount(self._context.offer, swap)
            await save_step(connection, step, self._context.clock())
            swap = step.swap

        if successor is None:
            return swap, main

        logger.info("The %s deposit %s is gone, so %s takes its place", self._context.asset, main.id, successor.id)
        await hand_over_the_main_place(connection, swap.id, successor.id)
        step = accept_main_deposit(self._context.offer, swap, successor.deposit.amount)
        await save_step(connection, step, self._context.clock())

        return step.swap, replace(successor, is_main=True, state=TxState(TxKind.PENDING))

    async def _follow_main(self, connection: PoolConnectionProxy, swap: Swap, main: SavedDeposit, answers: Answers) -> Swap:
        state = answers.states[main.id]
        counted = max(state.confirmations, main.state.confirmations)
        window = await self._save_answer(connection, main, TxState(state.kind, counted), answers.read)

        if state.kind is TxKind.CONFIRMED:
            return await self._settle(connection, swap, main)

        if counted > main.state.confirmations:
            event = confirmations_event(ConfirmedTransfer.DEPOSIT, counted, self._context.required_confirmations)
            await add_event(connection, swap.id, event, self._context.clock())

        if not answers.are_all_in or answers.read.through < window.deadline:
            return swap

        logger.warning("The %s deposit %s was not confirmed in time, so its swap failed", self._context.asset, main.id)
        step = fail_unconfirmed_deposit(swap, timedelta(seconds=self._limits.confirm_seconds))
        await save_step(connection, step, self._context.clock())

        return step.swap

    async def _refund_further(self, connection: PoolConnectionProxy, swap: Swap, deposit: SavedDeposit, answers: Answers) -> None:
        state = answers.states[deposit.id]
        await self._save_answer(connection, deposit, state, answers.read)

        if state.kind is TxKind.CONFIRMED and swap.status in FURTHER_REFUND_STATUSES:
            await insert_refund(connection, swap, deposit.id, deposit.deposit.amount)

    async def _settle(self, connection: PoolConnectionProxy, swap: Swap, main: SavedDeposit) -> Swap:
        received = main.deposit.amount

        if swap.status is SwapStatus.REFUNDING:
            step = confirm_deposit_to_refund(self._context.offer, swap)
            await save_step(connection, step, self._context.clock())
            await insert_refund(connection, swap, main.id, received)
        else:
            step = confirm_deposit(self._context.offer, await read_prices(connection), swap, received)
            await save_step(connection, step, self._context.clock())
            await insert_payout(connection, step.swap, main.id)

        return step.swap

    async def _note_answers(self, connection: PoolConnectionProxy, answers: Answers) -> None:
        for deposit in answers.unpaid:
            if state := answers.states.get(deposit.id):
                counted = max(state.confirmations, deposit.state.confirmations) if deposit.is_main else state.confirmations
                await self._save_answer(connection, deposit, TxState(state.kind, counted), answers.read)

    async def _save_answer(self, connection: PoolConnectionProxy, deposit: SavedDeposit, state: TxState, read: FinishedRead) -> ConfirmWindow:
        window = self._window(deposit, read)
        gone_since = (known_gone_since(deposit) or self._context.clock()) if state.kind in GONE_KINDS else None
        await save_deposit_answer(connection, deposit.id, state, window, gone_since)

        return window

    def _window(self, deposit: SavedDeposit, read: FinishedRead) -> ConfirmWindow:
        from_detection = ConfirmWindow(deposit.detected_at + timedelta(seconds=self._limits.confirm_seconds), deposit.detected_at)

        return without_silence(deposit.window or from_detection, read.started_at, self._limits.counted_silence_seconds)
