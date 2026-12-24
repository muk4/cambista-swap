import asyncio
import contextlib
import logging
import time
from dataclasses import replace
from datetime import UTC, datetime
from itertools import batched
from typing import TYPE_CHECKING

from cambista.chains.base import ProviderUnavailableError, Reading
from cambista.chains.sol.address_history import AddressHistory
from cambista.chains.sol.address_reader import AddressReader
from cambista.chains.sol.answers import ACCOUNTS, NUMBER
from cambista.chains.sol.provider import FINALIZED
from cambista.chains.sol.request_allowance import RequestAllowance, RequestAllowanceUsedError
from cambista.chains.sol.saved_progress import UNKNOWN, AddressProgress, Mark, SavedProgress

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from cambista.chains.base import Cursor, WatchedAddresses
    from cambista.chains.sol.answers import Account
    from cambista.chains.sol.history import SolanaHistory
    from cambista.chains.sol.provider import SolanaProvider
    from cambista.config import SolanaConfig

logger = logging.getLogger(__name__)

CLOCK = "SysvarC1ock11111111111111111111111111111111"
UNIX_TIME = {"offset": 32, "length": 8}
BALANCES_AND_TIME = {**FINALIZED, "encoding": "base64", "dataSlice": UNIX_TIME}


class DepositReader:
    def __init__(self, provider: SolanaProvider, history: SolanaHistory, config: SolanaConfig) -> None:
        self._provider = provider
        self._history = history
        self._config = config
        self._last_read: dict[str, int] = {}
        self._reads = 0
        self._answered_at: float | None = None

    async def read(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        if cursor is not None and not addresses and self._has_just_answered():
            return Reading([], SavedProgress(SavedProgress.read(cursor).slot).cursor, is_complete=True)

        deadline = asyncio.get_running_loop().time() + self._config.call_seconds

        try:
            async with asyncio.timeout_at(deadline):
                start = await self._first_start() if cursor is None else SavedProgress.read(cursor)
                balances, is_recent = await self._balances(addresses, start)
        except TimeoutError:
            message = "The provider did not answer in time"
            raise ProviderUnavailableError(message) from None

        self._answered_at = time.monotonic() if is_recent else None
        payments = await addresses.payments()
        whole = RequestAllowance(self._config.requests_for_read)
        for_one = self._config.requests_for_address
        histories = [AddressHistory(self._history, address, payments.get(address, ()), RequestAllowance(for_one, whole)) for address in balances]
        readers = [self._reader(history, start, now) for history, now in zip(histories, balances.values(), strict=True)]
        due = self._in_turn([reader for reader in readers if reader.is_due])

        failures: list[Exception] = []

        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout_at(deadline):
                await self._read_histories(due, whole, failures)

        reached = SavedProgress(
            min((balance.slot for balance in balances.values()), default=start.slot), {reader.address: reader.progress for reader in readers}
        )
        deposits = [deposit for reader in due for deposit in reader.deposits]

        is_complete = is_recent and all(reader.is_done for reader in due)

        return Reading(deposits, reached.cursor, is_complete=is_complete, is_current=is_recent, failures=tuple(failures))

    def _has_just_answered(self) -> bool:
        return self._answered_at is not None and time.monotonic() - self._answered_at < self._config.idle_seconds

    async def _first_start(self) -> SavedProgress:
        slot = await self._provider.ask(NUMBER, "getSlot", FINALIZED)

        return SavedProgress(max(0, slot - self._config.first_read_slots))

    async def _balances(self, addresses: Collection[str], start: SavedProgress) -> tuple[dict[str, Mark], bool]:
        balances: dict[str, Mark] = {}
        oldest = time.time()

        for some in [*batched(addresses, self._config.accounts_at_once - 1, strict=False)] or [()]:
            read_through = max([start.slot, *(start.addresses[address].reached.slot for address in some if address in start.addresses)])
            seen = await self._provider.seen(ACCOUNTS, "getMultipleAccounts", [CLOCK, *some], BALANCES_AND_TIME, since_slot=read_through)

            [clock, *accounts] = seen.value
            oldest = min(oldest, self._unix_time(clock))

            for address, account in zip(some, accounts, strict=True):
                balances[address] = Mark(0 if account is None else account.lamports, seen.context.slot)

        is_recent = time.time() - oldest <= self._config.newest_slot_seconds

        if not is_recent:
            logger.warning("The Solana provider stands still at %s, so its reads are not complete", datetime.fromtimestamp(oldest, UTC))

        return balances, is_recent

    def _unix_time(self, clock: Account | None) -> int:
        if clock is None or len(clock.data[0]) != UNIX_TIME["length"]:
            message = "The provider did not tell the time of its newest slot"
            raise ProviderUnavailableError(message)

        return int.from_bytes(clock.data[0], "little", signed=True)

    def _reader(self, history: AddressHistory, start: SavedProgress, now: Mark) -> AddressReader:
        known = start.addresses.get(history.address, AddressProgress(Mark(0 if now.lamports == 0 else UNKNOWN, start.slot)))
        stayed_empty = known.reached.lamports == 0 and now.lamports == 0 and not known.ahead and known.has_passed(history.payments)

        return AddressReader(replace(known, reached=now) if stayed_empty else known, now, history, self._config)

    def _in_turn(self, due: list[AddressReader]) -> list[AddressReader]:
        self._reads += 1
        self._last_read = {reader.address: self._last_read.get(reader.address, 0) for reader in due}

        return sorted(due, key=lambda reader: self._last_read[reader.address])

    async def _read_histories(self, due: list[AddressReader], whole: RequestAllowance, failures: list[Exception]) -> None:
        waiting = iter(due)

        await asyncio.gather(*(self._read_waiting(waiting, whole, failures) for _ in range(self._config.histories_at_once)))

    async def _read_waiting(self, waiting: Iterator[AddressReader], whole: RequestAllowance, failures: list[Exception]) -> None:
        for reader in waiting:
            if whole.is_used_up:
                return

            self._last_read[reader.address] = self._reads

            try:
                async with asyncio.timeout(self._config.address_seconds):
                    await reader.read()
            except RequestAllowanceUsedError:
                logger.info("%s has more transactions than one read may ask for, so the next read goes on with them", reader.address)
            except Exception as error:  # noqa: BLE001 - one address that cannot be read must not hold back the others
                logger.warning("The transactions of %s were not read to the end and will be read again: %r", reader.address, error)
                failures.append(error)
