import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, RejectedError, SignedTx, TxKind, TxState

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from cambista.chains.base import Cursor, Transfer


@dataclass
class _Transaction:
    number: int
    to_address: str
    amount: Decimal
    from_address: str | None = None
    block: int | None = None


@dataclass(frozen=True)
class _View:
    last_number: int
    height: int


class MemoryNetwork:
    def __init__(self, asset: str, address_check: Callable[[str], bool], required_confirmations: int, funds: Decimal = Decimal(0)) -> None:
        self._asset = asset
        self._address_check = address_check
        self._required_confirmations = required_confirmations
        self._id = uuid.uuid4().hex
        self._transactions: dict[str, _Transaction] = {}
        self._last_number = 0
        self._height = 0
        self._outdated_view: _View | None = None
        self.funds = funds
        self.forced_states: dict[str, TxState] = {}
        self.refused_addresses: set[str] = set()

    def is_valid_address(self, address: str) -> bool:
        return self._address_check(address)

    def deposit_address(self, index: int) -> str:
        return f"memory-{self._asset.lower()}-{index}"

    def payout_address(self) -> str:
        return f"memory-{self._asset.lower()}-payouts"

    async def balance(self, address: str) -> Decimal:
        balance = self.funds if address == self.payout_address() else Decimal(0)

        for tx_hash, transaction in self._transactions.items():
            if self._state(tx_hash).kind is TxKind.CONFIRMED:
                balance += transaction.amount * ((transaction.to_address == address) - (transaction.from_address == address))

        return balance

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> tuple[list[Deposit], Cursor]:
        network_id, _, number = (cursor or "").partition(":")
        start = int(number) if network_id == self._id else 0
        view = self._view()
        found = [
            Deposit(transaction.to_address, tx_hash, transaction.amount)
            for tx_hash, transaction in self._transactions.items()
            if start < transaction.number <= view.last_number and transaction.to_address in addresses
        ]

        return found, f"{self._id}:{max(start, view.last_number)}"

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return self._state(deposit.tx_hash)

    async def sign(self, transfer: Transfer) -> SignedTx:
        if transfer.to_address in self.refused_addresses:
            message = f"{transfer.to_address} does not accept transfers"
            raise RejectedError(message)

        raw_tx = json.dumps({"to": transfer.to_address, "amount": str(transfer.amount), "salt": uuid.uuid4().hex}).encode()

        return SignedTx(sha256(raw_tx).hexdigest(), raw_tx, {}, transfer.amount)

    async def broadcast(self, tx: SignedTx) -> None:
        if tx.tx_hash in self._transactions:
            message = f"{tx.tx_hash} is already known"
            raise RejectedError(message)

        content = json.loads(tx.raw_tx)
        self._add(tx.tx_hash, content["to"], Decimal(content["amount"]), self.payout_address())

    async def tx_state(self, tx: SignedTx) -> TxState:
        return self._state(tx.tx_hash)

    def pay(self, address: str, amount: Decimal) -> str:
        tx_hash = uuid.uuid4().hex
        self._add(tx_hash, address, amount)

        return tx_hash

    def mine(self, blocks: int = 1) -> None:
        for transaction in self._transactions.values():
            if transaction.block is None:
                transaction.block = self._height + 1

        self._height += blocks

    def forget(self, tx_hash: str) -> None:
        del self._transactions[tx_hash]

    def fall_behind(self) -> None:
        self._outdated_view = self._view()

    def catch_up(self) -> None:
        self._outdated_view = None

    def received(self, address: str) -> dict[str, Decimal]:
        return {tx_hash: transaction.amount for tx_hash, transaction in self._transactions.items() if transaction.to_address == address}

    def _add(self, tx_hash: str, address: str, amount: Decimal, from_address: str | None = None) -> None:
        self._last_number += 1
        self._transactions[tx_hash] = _Transaction(self._last_number, address, amount, from_address)

    def _view(self) -> _View:
        return self._outdated_view or _View(self._last_number, self._height)

    def _state(self, tx_hash: str) -> TxState:
        view = self._view()
        transaction = self._transactions.get(tx_hash)

        if tx_hash in self.forced_states:
            return self.forced_states[tx_hash]

        if transaction is None or transaction.number > view.last_number:
            return TxState(TxKind.UNKNOWN)

        confirmations = 0 if transaction.block is None else max(0, view.height - transaction.block + 1)

        return TxState(TxKind.CONFIRMED if confirmations >= self._required_confirmations else TxKind.PENDING, confirmations)
