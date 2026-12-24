import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, OtherNetworkDataError, ProviderUnavailableError, Reading
from cambista.chains.sol.answers import ACCOUNTS, NUMBER
from cambista.chains.sol.lamports import from_lamports
from cambista.chains.sol.provider import FINALIZED
from cambista.chains.sol.sent import NETWORK

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from cambista.chains.base import Cursor
    from cambista.chains.sol.answers import Account
    from cambista.chains.sol.history import Effect, Entry, SolanaHistory
    from cambista.chains.sol.provider import SolanaProvider
    from cambista.config import SolanaConfig

logger = logging.getLogger(__name__)

UNSETTLED = -1
STILL_OPEN = sys.maxsize
CLOCK = "SysvarC1ock11111111111111111111111111111111"
UNIX_TIME = {"offset": 32, "length": 8}
BALANCES_AND_TIME = {**FINALIZED, "encoding": "base64", "dataSlice": UNIX_TIME}


@dataclass(frozen=True)
class _Account:
    lamports: int
    slot: int


@dataclass(frozen=True)
class _Saved:
    slot: int
    accounts: dict[str, _Account] = field(default_factory=dict[str, _Account])

    @classmethod
    def read(cls, cursor: Cursor) -> _Saved:
        if not cursor.startswith("{"):
            raise OtherNetworkDataError(NETWORK)

        saved = json.loads(cursor)

        return cls(saved["slot"], {address: _Account(*account) for address, account in saved["accounts"].items()})

    @property
    def cursor(self) -> Cursor:
        accounts = {address: [account.lamports, account.slot] for address, account in self.accounts.items()}

        return json.dumps({"slot": self.slot, "accounts": accounts})


@dataclass(frozen=True)
class _Unread:
    address: str
    known: _Account
    now: _Account

    @property
    def is_changed(self) -> bool:
        return self.known.lamports != self.now.lamports


class _Progress:
    def __init__(self, start: _Saved, now: dict[str, _Account], *, is_recent: bool) -> None:
        self._is_recent = is_recent
        self._reached = dict(now)
        self._is_behind: set[str] = set()
        self._slot = min((account.slot for account in now.values()), default=start.slot)
        self.has_read_any = False
        self.found: list[Deposit] = []
        self.unread: list[_Unread] = []

        for address, account in now.items():
            known = start.accounts.get(address)

            if account.lamports > 0 or (known is not None and known.lamports != 0):
                self._reached[address] = known or _Account(UNSETTLED, start.slot)
                self.unread.append(_Unread(address, self._reached[address], account))

    @property
    def reading(self) -> Reading:
        return Reading(self.found, _Saved(self._slot, self._reached).cursor, is_complete=self._is_recent and not self._is_behind)

    def expect(self, due: list[_Unread]) -> None:
        self._is_behind = {account.address for account in due}

    def add(self, account: _Unread, reached: _Account, deposits: list[Deposit]) -> None:
        self.has_read_any = True
        self._reached[account.address] = reached
        self.found += deposits

        if reached == account.now:
            self._is_behind.remove(account.address)


class DepositReader:
    def __init__(self, provider: SolanaProvider, history: SolanaHistory, config: SolanaConfig) -> None:
        self._provider = provider
        self._history = history
        self._config = config
        self._moved_at: dict[str, int] = {}

    def expect_money_to_leave(self, address: str) -> None:
        self._moved_at[address] = STILL_OPEN

    def no_more_money_leaves(self, address: str, last_slot: int) -> None:
        self._moved_at[address] = last_slot

    async def read(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        if cursor is not None and not addresses:
            return Reading([], cursor, is_complete=True)

        progress: _Progress | None = None
        errors: list[BaseException] = []

        try:
            async with asyncio.timeout(self._config.call_seconds):
                start = await self._first_start() if cursor is None else _Saved.read(cursor)
                balances, is_recent = await self._balances(addresses, start)
                progress = _Progress(start, balances, is_recent=is_recent)
                due = self._due(progress.unread)
                progress.expect(due)

                for some in batched(due, self._config.histories_at_once, strict=False):
                    errors += await self._read_some(some, progress)
        except TimeoutError:
            errors.append(ProviderUnavailableError("The provider did not answer in time"))

        if progress is None or (errors and not progress.has_read_any):
            raise errors[0]

        if errors:
            logger.warning("Some Solana addresses were not read to the end and will be tried again: %r", errors[0])

        return progress.reading

    async def _first_start(self) -> _Saved:
        slot = await self._provider.ask(NUMBER, "getSlot", FINALIZED)

        return _Saved(max(0, slot - self._config.first_read_slots))

    async def _balances(self, addresses: Collection[str], start: _Saved) -> tuple[dict[str, _Account], bool]:
        balances: dict[str, _Account] = {}
        oldest = time.time()

        for some in batched(addresses, self._config.accounts_at_once - 1, strict=False):
            read_through = max([start.slot, *(start.accounts[address].slot for address in some if address in start.accounts)])
            seen = await self._provider.seen(ACCOUNTS, "getMultipleAccounts", [CLOCK, *some], BALANCES_AND_TIME, since_slot=read_through)

            [clock, *accounts] = seen.value
            oldest = min(oldest, self._unix_time(clock))

            for address, account in zip(some, accounts, strict=True):
                balances[address] = _Account(0 if account is None else account.lamports, seen.context.slot)

        is_recent = time.time() - oldest <= self._config.newest_slot_seconds

        if not is_recent:
            logger.warning("The Solana provider stands still at %s, so its reads are not complete", datetime.fromtimestamp(oldest, UTC))

        return balances, is_recent

    def _unix_time(self, clock: Account | None) -> int:
        if clock is None or len(clock.data[0]) != UNIX_TIME["length"]:
            message = "The provider did not tell the time of its newest slot"
            raise ProviderUnavailableError(message)

        return int.from_bytes(clock.data[0], "little", signed=True)

    def _due(self, unread: list[_Unread]) -> list[_Unread]:
        return sorted(filter(self._is_due, unread), key=lambda account: account.known.slot)

    def _is_due(self, account: _Unread) -> bool:
        has_moved = account.known.slot < self._moved_at.get(account.address, STILL_OPEN)

        return account.is_changed or has_moved or account.now.slot - account.known.slot >= self._config.full_read_slots

    async def _read_some(self, some: Sequence[_Unread], progress: _Progress) -> list[BaseException]:
        errors: list[BaseException] = []
        histories = await asyncio.gather(*map(self._read_history, some), return_exceptions=True)

        for account, history in zip(some, histories, strict=True):
            if isinstance(history, BaseException):
                errors.append(history)
            else:
                progress.add(account, *history)
                self._moved_at.setdefault(account.address, 0)

        return errors

    async def _read_history(self, account: _Unread) -> tuple[_Account, list[Deposit]]:
        entries = await self._history.between(account.address, account.known.slot, account.now.slot)
        part, reached = self._first_part(entries.new, account.now)
        effects = {entry: await self._history.effect(account.address, entry) for entry in part if not entry.has_failed}
        deposits = [
            Deposit(account.address, entry.signature, from_lamports(effect.received)) for entry, effect in effects.items() if effect.received > 0
        ]

        if reached == account.now and account.is_changed and not await self._is_explained(account, entries.newest, effects):
            logger.warning("The history of %s does not explain its balance yet, so it is read again", account.address)
            reached = account.known

        return reached, deposits

    async def _is_explained(self, account: _Unread, newest: Entry | None, effects: Mapping[Entry, Effect]) -> bool:
        if newest is None:
            return account.now.lamports == 0

        effect = effects.get(newest) or await self._history.effect(account.address, newest)

        return effect.balance_after == account.now.lamports

    def _first_part(self, entries: list[Entry], now: _Account) -> tuple[list[Entry], _Account]:
        if len(entries) <= self._config.transactions_at_once:
            return entries, now

        next_slot = entries[self._config.transactions_at_once].slot
        part = [entry for entry in entries if entry.slot < next_slot] or [entry for entry in entries if entry.slot == next_slot]

        return part, _Account(UNSETTLED, part[-1].slot)
