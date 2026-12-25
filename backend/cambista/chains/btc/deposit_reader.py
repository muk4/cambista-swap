import asyncio
import math
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, ProviderUnavailableError, Reading, TxKind, TxState
from cambista.chains.btc.address_listener import AddressListener
from cambista.chains.btc.answers import TRANSACTIONS
from cambista.chains.btc.satoshi import from_satoshi
from cambista.chains.btc.saved_data import check_cursor, cursor_after
from cambista.chains.btc.tip import Tip

if TYPE_CHECKING:
    from collections.abc import Collection

    from cambista.chains.base import Cursor
    from cambista.chains.btc.answers import Transaction
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig


def state_of(transaction: Transaction) -> TxState:
    return TxState(TxKind.CONFIRMED, 1) if transaction.status.is_confirmed else TxState(TxKind.PENDING)


@dataclass(frozen=True)
class _AddressRead:
    started_at: float
    transactions: list[Transaction]


class DepositReader:
    def __init__(self, provider: BitcoinProvider, config: BitcoinConfig) -> None:
        self._provider = provider
        self._config = config
        self._now = provider.now
        self._tip = Tip(provider, config)
        self._listener = AddressListener(provider, config, self._note_news)
        self._copy = uuid.uuid4().hex
        self._number = 0
        self._reads: dict[str, _AddressRead] = {}
        self._news: dict[str, float] = {}
        self._untold: set[str] = set()
        self._tried: dict[str, float] = {}
        self._tip_read_at: float | None = None
        self._failing_since: float | None = None

    async def read(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        check_cursor(cursor)
        started_at = self._now()
        self._keep_only(addresses)
        self._listener.follow(addresses)

        if cursor == cursor_after(self._copy, self._number):
            self._untold.clear()

        has_answer = await self._ask(addresses)
        self._number += 1
        is_current = self._tip.is_current
        is_complete = is_current and all(address in self._reads for address in addresses)
        oldest = min((self._reads[address].started_at for address in addresses), default=started_at) if is_complete else started_at

        return Reading(
            [deposit for address in sorted(self._untold) for deposit in self._deposits_to(address)],
            cursor_after(self._copy, self._number),
            is_complete=is_complete,
            is_current=is_current if has_answer or not is_current else None,
            age_seconds=max(0, started_at - oldest),
        )

    def last_seen(self, deposit: Deposit) -> TxState | None:
        read = self._reads.get(deposit.address)

        if read is None or self._now() - read.started_at >= self._config.kept_seconds:
            return None

        return next((state_of(transaction) for transaction in read.transactions if transaction.tx_hash == deposit.tx_hash), None)

    async def close(self) -> None:
        await self._listener.close()

    def _note_news(self, address: str) -> None:
        self._news[address] = self._now()

    def _keep_only(self, addresses: Collection[str]) -> None:
        self._reads = {address: read for address, read in self._reads.items() if address in addresses}
        self._news = {address: told_at for address, told_at in self._news.items() if address in addresses}
        self._tried = {address: tried_at for address, tried_at in self._tried.items() if address in addresses}
        self._untold = {address for address in self._untold if address in addresses}

    async def _ask(self, addresses: Collection[str]) -> bool:
        started_at = self._now()
        failures: list[Exception] = []
        answers = 0

        try:
            async with asyncio.timeout(self._config.call_seconds):
                answers += await self._read_tip()

                for address in self._due(addresses):
                    if not self._provider.is_paused:
                        answers += await self._read_address(address, failures)
        except (ProviderUnavailableError, TimeoutError) as error:
            failures.append(error)

        if answers > 0:
            self._failing_since = None
        elif failures:
            self._note_failure(started_at, failures[0])

        return answers > 0

    def _note_failure(self, at: float, reason: Exception) -> None:
        self._failing_since = at if self._failing_since is None else self._failing_since

        if at - self._failing_since >= self._config.patience_seconds or self._tip_read_at is None:
            message = f"No Bitcoin address was read: {reason!r}"
            raise ProviderUnavailableError(message)

    async def _read_tip(self) -> int:
        read_at = self._tip_read_at

        if read_at is not None and self._tip.is_current and self._now() - read_at < self._config.tip_seconds:
            return 0

        await self._tip.read()
        self._tip_read_at = self._now()

        return 1

    def _due(self, addresses: Collection[str]) -> list[str]:
        in_turn = sorted(filter(self._is_due, addresses), key=lambda address: self._tried.get(address, -math.inf))
        told = [address for address in in_turn if address in self._news][: self._config.reads_at_once - 1]

        return [*told, *(address for address in in_turn if address not in told)][: self._config.reads_at_once]

    def _is_due(self, address: str) -> bool:
        read = self._reads.get(address)

        return read is None or address in self._news or self._now() - read.started_at >= self._config.reread_seconds

    async def _read_address(self, address: str, failures: list[Exception]) -> int:
        started_at = self._now()
        self._tried[address] = started_at

        try:
            transactions = await self._provider.ask(TRANSACTIONS, f"/address/{address}/txs")
        except ProviderUnavailableError as error:
            failures.append(error)

            return 0

        self._reads[address] = _AddressRead(started_at, transactions)
        self._untold.add(address)

        if self._news.get(address, started_at) <= started_at:
            self._news.pop(address, None)

        return 1

    def _deposits_to(self, address: str) -> list[Deposit]:
        return [
            Deposit(address, transaction.tx_hash, from_satoshi(received))
            for transaction in reversed(self._reads[address].transactions)
            if (received := transaction.paid_to(address)) > 0
        ]
