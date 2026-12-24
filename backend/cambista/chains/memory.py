import json
import uuid
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import TYPE_CHECKING

from cambista.chains.base import TEST_WALLET_INDEX, AmountBelowFeeError, Deposit, Reading, RejectedError, SignedTx, TxKind, TxState
from cambista.domain.amounts import EXACT
from cambista.domain.fees import after_network_fee

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable

    from cambista.chains.base import Cursor, Transfer


@dataclass
class _Transaction:
    number: int
    to_address: str
    amount: Decimal
    from_address: str | None = None
    fee: Decimal = Decimal(0)
    block: int | None = None


@dataclass(frozen=True)
class _View:
    last_number: int
    height: int


class MemoryNetwork:
    def __init__(
        self,
        asset: str,
        address_check: Callable[[str], bool],
        required_confirmations: int,
        fee: Decimal,
        funds: Decimal = Decimal(0),
    ) -> None:
        self._asset = asset
        self._address_check = address_check
        self._required_confirmations = required_confirmations
        self._id = uuid.uuid4().hex
        self._transactions: dict[str, _Transaction] = {}
        self._forgotten: dict[str, _Transaction] = {}
        self._last_number = 0
        self._height = 0
        self._outdated_view: _View | None = None
        self.fee = fee
        self.funds = funds
        self.test_funds = funds
        self.forced_states: dict[str, TxState] = {}
        self.refused_addresses: set[str] = set()
        self.read_limit: int | None = None

    async def check_testnet(self) -> None:
        return

    def is_valid_address(self, address: str) -> bool:
        return self._address_check(address)

    def deposit_address(self, index: int) -> str:
        return f"memory-{self._asset.lower()}-{index}"

    def payout_address(self) -> str:
        return f"memory-{self._asset.lower()}-payouts"

    async def balance(self, address: str) -> Decimal:
        confirmed = [transaction for tx_hash, transaction in self._transactions.items() if self._state(tx_hash).kind is TxKind.CONFIRMED]

        return self._left_after(confirmed, address)

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        network_id, _, number = (cursor or "").partition(":")
        start = int(number) if network_id == self._id else 0
        head = self._view().last_number
        end = head if self.read_limit is None else min(head, start + self.read_limit)
        found = [
            Deposit(transaction.to_address, tx_hash, transaction.amount)
            for tx_hash, transaction in self._transactions.items()
            if start < transaction.number <= end and transaction.to_address in addresses
        ]

        return Reading(found, f"{self._id}:{max(start, end)}", is_complete=end == head, is_current=True)

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return self._state(deposit.tx_hash)

    async def transfer_fee(self, transfer: Transfer) -> Decimal:  # noqa: ARG002 - this network asks the same fee for every transfer
        return self.fee

    async def sign(self, transfer: Transfer) -> SignedTx:
        if transfer.to_address in self.refused_addresses:
            message = f"{transfer.to_address} does not accept transfers"
            raise RejectedError(message)

        sender = self.payout_address()
        amount = transfer.amount

        if transfer.from_index is not None:
            sender = self.deposit_address(transfer.from_index)

        if transfer.takes_fee_from_amount:
            amount = self._amount_left_after_fee(sender, transfer.amount)
        elif transfer.from_index == TEST_WALLET_INDEX:
            self._check_it_holds(sender, transfer.amount + self.fee)

        content = {"from": sender, "to": transfer.to_address, "amount": str(amount), "fee": str(self.fee), "salt": uuid.uuid4().hex}
        raw_tx = json.dumps(content).encode()

        return SignedTx(sha256(raw_tx).hexdigest(), raw_tx, {}, amount)

    async def broadcast(self, tx: SignedTx) -> None:
        if tx.tx_hash in self._transactions:
            return

        content = json.loads(tx.raw_tx)
        self._add(tx.tx_hash, content["to"], Decimal(content["amount"]), content["from"], Decimal(content["fee"]))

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
        self._forgotten[tx_hash] = self._transactions.pop(tx_hash)

    def bring_back(self, tx_hash: str) -> None:
        returned = self._forgotten.pop(tx_hash)
        self._add(tx_hash, returned.to_address, returned.amount, returned.from_address, returned.fee)

    def fall_behind(self) -> None:
        self._outdated_view = self._view()

    def catch_up(self) -> None:
        self._outdated_view = None

    def received(self, address: str) -> dict[str, Decimal]:
        return {tx_hash: transaction.amount for tx_hash, transaction in self._transactions.items() if transaction.to_address == address}

    def held(self, address: str) -> Decimal:
        return self._left_after(self._transactions.values(), address)

    def _left_after(self, transactions: Iterable[_Transaction], address: str) -> Decimal:
        started_with = {self.payout_address(): self.funds, self.deposit_address(TEST_WALLET_INDEX): self.test_funds}
        left = started_with.get(address, Decimal(0))

        with localcontext(EXACT):
            for transaction in transactions:
                if transaction.to_address == address:
                    left += transaction.amount

                if transaction.from_address == address:
                    left -= transaction.amount + transaction.fee

        return left

    def _amount_left_after_fee(self, address: str, amount: Decimal) -> Decimal:
        left = after_network_fee(amount, self.fee)

        if left <= 0:
            message = f"The fee of {self.fee} {self._asset} takes all of {amount}"
            raise AmountBelowFeeError(message)

        self._check_it_holds(address, amount)

        return left

    def _check_it_holds(self, address: str, amount: Decimal) -> None:
        if self.held(address) < amount:
            message = f"{address} does not hold {amount} {self._asset}"
            raise RejectedError(message)

    def _add(self, tx_hash: str, address: str, amount: Decimal, from_address: str | None = None, fee: Decimal = Decimal(0)) -> None:
        self._last_number += 1
        self._transactions[tx_hash] = _Transaction(self._last_number, address, amount, from_address, fee)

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
