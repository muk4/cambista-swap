import asyncio
import logging
import math
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, ProviderUnavailableError, Reading, TxKind, TxState
from cambista.chains.btc.address_listener import AddressListener
from cambista.chains.btc.answers import TRANSACTIONS
from cambista.chains.btc.provider import RefusedRequestError, TooLongAnswerError
from cambista.chains.btc.satoshi import from_satoshi
from cambista.chains.btc.saved_data import check_cursor, cursor_after
from cambista.chains.btc.tip import Tip

if TYPE_CHECKING:
    from collections.abc import Collection

    from cambista.chains.base import Cursor
    from cambista.chains.btc.answers import Transaction
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig


logger = logging.getLogger(__name__)


def state_of(transaction: Transaction) -> TxState:
    return TxState(TxKind.CONFIRMED, 1) if transaction.status.is_confirmed else TxState(TxKind.PENDING)


@dataclass(frozen=True)
class _AddressRead:
    started_at: float
    deposits: tuple[tuple[Deposit, TxState], ...]


def _deposits_to(address: str, transactions: list[Transaction]) -> tuple[tuple[Deposit, TxState], ...]:
    return tuple(
        (Deposit(address, transaction.tx_hash, from_satoshi(received)), state_of(transaction))
        for transaction in reversed(transactions)
        if (received := transaction.paid_to(address)) > 0
    )


class DepositReader:
    def __init__(self, provider: BitcoinProvider, config: BitcoinConfig, unused_address: str) -> None:
        self._provider = provider
        self._config = config
        self._unused_address = unused_address
        self._now = provider.now
        self._tip = Tip(provider, config)
        self._listener = AddressListener(provider, config, self._note_news)
        self._copy = uuid.uuid4().hex
        self._number = 0
        self._reads: dict[str, _AddressRead] = {}
        self._news: dict[str, float] = {}
        self._untold: set[str] = set()
        self._tried: dict[str, float] = {}
        self._failing: dict[str, float] = {}
        self._refused: set[str] = set()
        self._proven: dict[str, float] = {}
        self._answered_at = -math.inf
        self._tip_read_at: float | None = None
        self._failing_since: float | None = None
        self._last_failure: Exception | None = None
        self._is_unused_address_asked = False

    async def read(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        check_cursor(cursor)
        started_at = self._now()
        self._keep_only(addresses)
        self._listener.follow(addresses)

        if cursor == cursor_after(self._copy, self._number):
            self._untold.clear()

        self._number += 1
        has_answer = await self._ask(addresses)
        is_current = self._tip.is_current
        unread = {address: started_at - self._proven[address] for address in addresses if self._is_unread(address)} if is_current else {}
        followed = [address for address in addresses if address not in unread]
        is_complete = is_current and all(address in self._reads for address in followed)
        oldest = min((self._reads[address].started_at for address in followed), default=started_at) if is_complete else started_at

        return Reading(
            [deposit for address in sorted(self._untold) for deposit, _ in self._reads[address].deposits],
            cursor_after(self._copy, self._number),
            is_complete=is_complete,
            is_current=is_current if has_answer or not is_current else None,
            age_seconds=max(0, started_at - oldest),
            unread=unread,
        )

    def last_seen(self, deposit: Deposit) -> TxState | None:
        read = self._reads.get(deposit.address)

        if read is None or self._now() - read.started_at >= self._config.kept_seconds:
            return None

        return next((state for found, state in read.deposits if found.tx_hash == deposit.tx_hash), None)

    async def close(self) -> None:
        await self._listener.close()

    def _note_news(self, address: str) -> None:
        self._news[address] = self._now()

    def _keep_only(self, addresses: Collection[str]) -> None:
        self._reads = {address: read for address, read in self._reads.items() if address in addresses}
        self._news = {address: told_at for address, told_at in self._news.items() if address in addresses}
        self._tried = {address: tried_at for address, tried_at in self._tried.items() if address in addresses}
        self._failing = {address: failed_at for address, failed_at in self._failing.items() if address in addresses}
        self._proven = {address: tried_at for address, tried_at in self._proven.items() if address in addresses}
        self._untold = {address for address in self._untold if address in addresses}
        self._refused = {address for address in self._refused if address in addresses}

    async def _ask(self, addresses: Collection[str]) -> bool:
        started_at = self._now()
        has_tip = False

        try:
            async with asyncio.timeout(self._config.call_seconds):
                has_tip = await self._read_tip()

                self._is_unused_address_asked = self._failing_since is not None and not self._is_unused_address_asked

                if self._is_unused_address_asked:
                    await self._ask_about_the_unused_address()

                for address in self._due(addresses):
                    if not self._provider.is_paused:
                        await self._read_address(address)
        except (ProviderUnavailableError, TimeoutError) as error:
            self._note_failure(error)

        self._stop_when_nothing_is_read()

        return self._answered_at >= started_at or (has_tip and self._failing_since is None)

    def _note_failure(self, reason: Exception) -> None:
        self._failing_since = self._now() if self._failing_since is None else self._failing_since
        self._last_failure = reason

    def _note_answer(self) -> None:
        self._answered_at = self._now()
        self._failing_since = None
        self._proven |= {address: self._tried[address] for address in self._failing}

    def _stop_when_nothing_is_read(self) -> None:
        if self._failing_since is None:
            return

        is_outage = self._now() - self._failing_since >= self._config.patience_seconds

        if is_outage:
            self._failing.clear()
            self._refused.clear()
            self._proven.clear()

        if is_outage or self._tip_read_at is None:
            message = f"No Bitcoin address was read: {self._last_failure!r}"
            raise ProviderUnavailableError(message)

    async def _ask_about_the_unused_address(self) -> None:
        await self._provider.ask(TRANSACTIONS, f"/address/{self._unused_address}/txs")
        self._note_answer()

    async def _read_tip(self) -> bool:
        read_at = self._tip_read_at

        if read_at is not None and self._tip.is_current and self._now() - read_at < self._config.tip_seconds:
            return False

        await self._tip.read()
        self._tip_read_at = self._now()

        return True

    def _due(self, addresses: Collection[str]) -> list[str]:
        in_turn = sorted(filter(self._is_due, addresses), key=lambda address: self._tried.get(address, -math.inf))
        told = [address for address in in_turn if address in self._news][: self._config.reads_at_once - 1]

        return [*told, *(address for address in in_turn if address not in told)][: self._config.reads_at_once]

    def _is_unread(self, address: str) -> bool:
        return address in self._refused and address in self._proven and self._now() - self._failing[address] >= self._config.patience_seconds

    def _is_due(self, address: str) -> bool:
        read = self._reads.get(address)

        if address in self._refused:
            return self._now() - self._tried[address] >= self._config.reread_seconds

        return read is None or address in self._news or self._now() - read.started_at >= self._config.reread_seconds

    async def _read_address(self, address: str) -> None:
        started_at = self._now()
        self._tried[address] = started_at

        if self._answered_at > self._failing.setdefault(address, started_at):
            self._refused.add(address)

        try:
            transactions = await self._provider.ask(TRANSACTIONS, f"/address/{address}/txs")
        except (RefusedRequestError, TooLongAnswerError) as error:
            logger.warning("The provider does not tell what %s received: %s", address, error)
            self._refused.add(address)
            self._note_failure(error)

            return
        except ProviderUnavailableError as error:
            self._note_failure(error)

            return

        self._reads[address] = _AddressRead(started_at, _deposits_to(address, transactions))
        self._untold.add(address)
        self._failing.pop(address)
        self._proven.pop(address, None)
        self._refused.discard(address)
        self._note_answer()

        if self._news.get(address, started_at) <= started_at:
            self._news.pop(address, None)
