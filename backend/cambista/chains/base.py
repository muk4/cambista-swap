import asyncio
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from decimal import Decimal

    from cambista.seed_keys import SeedKeys

type Cursor = str

TOO_MANY_REQUESTS = 429
LIMIT_EXCEEDED_OR_NODE_BEHIND = -32005
FIRST_SERVER_ERROR = 500
TRY_LATER_CODES = (TOO_MANY_REQUESTS, LIMIT_EXCEEDED_OR_NODE_BEHIND)
TEST_WALLET_INDEX = 0
TRY_LATER_PHRASES = (
    "unable to complete request at this time",
    "client should retry",
    "please try again",
    "header not found",
    "block not found",
    "unknown block",
)


class TxKind(StrEnum):
    UNKNOWN = "unknown"
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REVERTED = "reverted"
    DEAD = "dead"


OPEN_KINDS = (TxKind.UNKNOWN, TxKind.PENDING)
FOUND_KINDS = (TxKind.PENDING, TxKind.CONFIRMED)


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
    is_current: bool | None = None
    failures: tuple[Exception, ...] = ()
    age_seconds: float = 0
    unread: Mapping[str, float] = field(default_factory=dict[str, float])


@dataclass(frozen=True)
class Transfer:
    from_index: int | None
    to_address: str
    amount: Decimal
    after: Mapping[str, str] | None = None
    deposit: str | None = None
    recent: tuple[Mapping[str, str], ...] = ()

    @property
    def takes_fee_from_amount(self) -> bool:
        return self.from_index not in {None, TEST_WALLET_INDEX}


@dataclass(frozen=True)
class SignedTx:
    tx_hash: str
    raw_tx: bytes = field(repr=False)
    chain_data: Mapping[str, str]
    amount: Decimal


class ProviderUnavailableError(Exception):
    pass


class TryLaterError(ProviderUnavailableError):
    pass


class WrongNetworkError(Exception):
    pass


class RejectedError(Exception):
    pass


class AmountBelowFeeError(Exception):
    pass


class OtherNetworkDataError(Exception):
    def __init__(self, network: str) -> None:
        super().__init__(f"The database has data saved by the in-memory {network} network, so use an empty database")


class ProviderKey:
    def __init__(self, url: str) -> None:
        self._key = urlsplit(url).path.strip("/").rpartition("/")[2]

    def hidden_in(self, said: str) -> str:
        return said.replace(self._key, "...") if self._key else said


def failed_with_status(method: str, status: int) -> ProviderUnavailableError:
    kind = TryLaterError if status == TOO_MANY_REQUESTS or status >= FIRST_SERVER_ERROR else ProviderUnavailableError

    return kind(f"{method} failed with status {status}")


def failed_with_answer(message: str, code: object, said: str) -> ProviderUnavailableError:
    means_later = code in TRY_LATER_CODES or any(phrase in said.lower() for phrase in TRY_LATER_PHRASES)

    return TryLaterError(message) if means_later else ProviderUnavailableError(message)


async def answer_within[Answer](seconds: float, call: Awaitable[Answer]) -> Answer:
    try:
        async with asyncio.timeout(seconds):
            return await call
    except TimeoutError:
        message = f"The provider did not answer in {seconds} seconds"
        raise ProviderUnavailableError(message) from None


class OwnAddresses[OwnKeys: SeedKeys]:
    def __init__(self, payout_keys: OwnKeys, deposit_keys: OwnKeys, address_check: Callable[[str], bool]) -> None:
        self._payout_keys = payout_keys
        self._deposit_keys = deposit_keys
        self._address_check = address_check

    def is_valid_address(self, address: str) -> bool:
        return self._address_check(address)

    def deposit_address(self, index: int) -> str:
        return self._deposit_keys.address(index)

    def payout_address(self) -> str:
        return self._payout_keys.address(0)


class WatchedAddresses(Collection[str], Protocol):
    async def payments(self) -> Mapping[str, Collection[str]]: ...


class ChainAdapter(Protocol):
    async def check_testnet(self) -> None: ...

    def is_valid_address(self, address: str) -> bool: ...

    def deposit_address(self, index: int) -> str: ...

    def payout_address(self) -> str: ...

    async def balance(self, address: str) -> Decimal: ...

    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading: ...

    async def deposit_state(self, deposit: Deposit) -> TxState: ...

    async def transfer_fee(self, transfer: Transfer) -> Decimal: ...

    async def sign(self, transfer: Transfer) -> SignedTx: ...

    async def broadcast(self, tx: SignedTx) -> None: ...

    async def tx_state(self, tx: SignedTx) -> TxState: ...
