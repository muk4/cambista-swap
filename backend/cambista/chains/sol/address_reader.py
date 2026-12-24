import logging
from dataclasses import replace
from itertools import dropwhile, takewhile
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit
from cambista.chains.sol.history import Entry
from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.saved_progress import UNKNOWN, AddressProgress, Mark

if TYPE_CHECKING:
    from cambista.chains.sol.address_history import AddressHistory
    from cambista.chains.sol.history import Effect
    from cambista.config import SolanaConfig

logger = logging.getLogger(__name__)


class AddressReader:
    def __init__(self, progress: AddressProgress, now: Mark, history: AddressHistory, config: SolanaConfig) -> None:
        self.progress = progress
        self.deposits: list[Deposit] = []
        self.is_done = False
        self._now = now
        self._history = history
        self._config = config
        self._large = to_lamports(config.large_transfer)
        self._newest: Mark | None = None
        self._start: AddressProgress | None = None
        self._listed: list[Entry] = []

    @property
    def address(self) -> str:
        return self._history.address

    @property
    def is_due(self) -> bool:
        if self.progress.reached == self._now or self.progress.deposits >= self._config.deposits_for_address:
            return False

        is_long_ago = self._now.slot - self.progress.reached.slot >= self._config.full_read_slots

        return (
            is_long_ago or not self.progress.has_passed(self._history.payments) or bool(self.progress.ahead) or not self._is_still(self._now.lamports)
        )

    async def read(self) -> None:
        while not self.is_done:
            if self.progress.ahead:
                await self._go_on()
            elif self._newest is None:
                await self._look_at_the_newest()
            elif self._newest.lamports == self._now.lamports:
                self._finish()
            else:
                self._leave_for_later()

                return

    @property
    def _is_flooded(self) -> bool:
        return self.progress.small_transfers >= self._config.small_transfers

    def _is_still(self, lamports: int) -> bool:
        return abs(lamports - self.progress.reached.lamports) < (self._large if self._is_flooded else 1)

    def _is_new(self, entry: Entry) -> bool:
        reached = self.progress.reached

        return entry.slot > reached.slot or (entry.slot == reached.slot and reached.signature not in {"", entry.signature})

    async def _mark(self, entry: Entry) -> Mark:
        return Mark((await self._history.effect(entry.signature)).balance_after, entry.slot, entry.signature)

    async def _look_at_the_newest(self) -> None:
        page = await self._history.page(self._now.slot)

        while page.entries and not page.is_last and page.entries[-1].slot > self._now.slot:
            page = await self._history.page(self._now.slot, page.entries[-1].signature)

        entries = [entry for entry in page.entries if entry.slot <= self._now.slot]
        reached = self.progress.reached

        if entries and self._is_new(entries[0]):
            before = self.progress
            self._newest = await self._mark(entries[0])
            self.progress = replace(before, ahead=(self._newest,))
            await self._go_down(entries[1:], is_last=page.is_last)

            if 0 < len(self._listed) <= self._config.transactions_one_by_one and self._newest.lamports != self._now.lamports:
                self._start = before
        elif reached.lamports != UNKNOWN:
            self._newest = reached
        else:
            self._newest = await self._mark(entries[0]) if entries else Mark(0, self._now.slot)

    async def _go_on(self) -> None:
        goal = self.progress.ahead[-1]
        has_nothing = self._is_still(goal.lamports)

        if self._is_flooded and has_nothing and self.progress.has_passed(self._history.payments):
            self._arrive(goal)
            return

        places = [place for place, entry in enumerate(self._listed) if entry.signature == goal.signature]

        if not places:
            page = await self._history.page(self._now.slot, goal.signature)
            await self._go_down(page.entries, is_last=page.is_last)
            return

        part = self._listed[: places[0] + 1]
        is_long = len(part) > self._config.transactions_one_by_one
        has_payment = any(entry.signature in self._history.payments for entry in part)

        if has_nothing and (is_long or self._is_flooded) and not has_payment:
            self._arrive(goal)
        elif len(part) == 1:
            self._take(goal, await self._history.effect(goal.signature))
        else:
            self._put_ahead(await self._mark(part[len(part) // 2 - 1]))

    async def _go_down(self, entries: list[Entry], *, is_last: bool) -> None:
        new = [*takewhile(self._is_new, entries)]

        if is_last or len(new) < len(entries):
            goal = self.progress.ahead[-1]
            waiting = [entry for entry in reversed(new) if not entry.has_failed or entry.signature in self._history.payments]
            self._listed = [*waiting, Entry(goal.signature, goal.slot)]
        elif new:
            self._put_ahead(await self._mark(new[-1]))

    def _take(self, goal: Mark, effect: Effect) -> None:
        known = self.progress.reached.lamports
        change = effect.received if known == UNKNOWN else abs(goal.lamports - known)
        was_flooded = self._is_flooded
        self._arrive(goal)

        if goal.signature in self._history.payments:
            self.progress = replace(self.progress, payments=(*self.progress.payments, goal.signature))
        elif 0 < change < self._large:
            self.progress = replace(self.progress, small_transfers=self.progress.small_transfers + 1)

        if self._is_flooded and not was_flooded:
            logger.warning(
                "%s got %s small transfers, so from now on only changes of at least %s SOL are looked for there",
                self.address,
                self.progress.small_transfers,
                self._config.large_transfer,
            )

        if effect.received > 0:
            self.deposits.append(Deposit(self.address, goal.signature, from_lamports(effect.received)))
            self.progress = replace(self.progress, deposits=self.progress.deposits + 1)

        if self.progress.deposits >= self._config.deposits_for_address:
            logger.error("%s got %s deposits, so whatever comes later stays there until somebody sends it back", self.address, self.progress.deposits)
            self._finish()

    def _put_ahead(self, mark: Mark) -> None:
        self.progress = replace(self.progress, ahead=(*self.progress.ahead, mark))

    def _arrive(self, mark: Mark) -> None:
        self.progress = replace(self.progress, reached=mark, ahead=self.progress.ahead[:-1])
        self._listed = [*dropwhile(lambda entry: entry.signature != mark.signature, self._listed)][1:]

    def _finish(self) -> None:
        self.progress = replace(self.progress, reached=Mark(self._now.lamports, self._now.slot), ahead=())
        self.is_done = True

    def _leave_for_later(self) -> None:
        logger.warning("The history of %s does not explain its balance yet, so it is read again", self.address)

        if self._start is not None:
            self.progress = self._start
