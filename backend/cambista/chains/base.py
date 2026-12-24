from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from decimal import Decimal

type Cursor = str


class TxKind(StrEnum):
    UNKNOWN = "unknown"
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REVERTED = "reverted"
    DEAD = "dead"


@dataclass(frozen=True)
class TxState:
    kind: TxKind
    confirmations: int = 0


@dataclass(frozen=True)
class Deposit:
    address: str
    tx_hash: str
    amount: Decimal


@dataclass(frozen=True)
class Reading:
    deposits: list[Deposit]
    cursor: Cursor
    is_complete: bool


@dataclass(frozen=True)
class Transfer:
    from_index: int | None
    to_address: str
    amount: Decimal
    after: Mapping[str, str] | None = None


@dataclass(frozen=True)
class SignedTx:
    tx_hash: str
    raw_tx: bytes = field(repr=False)
    chain_data: Mapping[str, str]
    amount: Decimal


class ProviderUnavailableError(Exception):
    pass


class WrongNetworkError(Exception):
    pass


class RejectedError(Exception):
    pass


class AmountBelowFeeError(Exception):
    pass


class ChainAdapter(Protocol):
    async def check_testnet(self) -> None: ...

    def is_valid_address(self, address: str) -> bool: ...

    def deposit_address(self, index: int) -> str: ...

    def payout_address(self) -> str: ...

    async def balance(self, address: str) -> Decimal: ...

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> Reading: ...

    async def deposit_state(self, deposit: Deposit) -> TxState: ...

    async def sign(self, transfer: Transfer) -> SignedTx: ...

    async def broadcast(self, tx: SignedTx) -> None: ...

    async def tx_state(self, tx: SignedTx) -> TxState: ...
