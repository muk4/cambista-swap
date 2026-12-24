import json
from dataclasses import astuple, dataclass, field
from typing import TYPE_CHECKING

from cambista.chains.base import OtherNetworkDataError
from cambista.chains.sol.sent import NETWORK

if TYPE_CHECKING:
    from collections.abc import Collection

    from cambista.chains.base import Cursor

UNKNOWN = -1


@dataclass(frozen=True)
class Mark:
    lamports: int
    slot: int
    signature: str = ""


@dataclass(frozen=True)
class AddressProgress:
    reached: Mark
    small_transfers: int = 0
    deposits: int = 0
    ahead: tuple[Mark, ...] = ()
    payments: tuple[str, ...] = ()

    def has_passed(self, payments: Collection[str]) -> bool:
        return all(payment in self.payments for payment in payments)


@dataclass(frozen=True)
class SavedProgress:
    slot: int
    addresses: dict[str, AddressProgress] = field(default_factory=dict[str, AddressProgress])

    @classmethod
    def read(cls, cursor: Cursor) -> SavedProgress:
        if not cursor.startswith("{"):
            raise OtherNetworkDataError(NETWORK)

        saved = json.loads(cursor)
        addresses = {
            address: AddressProgress(Mark(*reached), small_transfers, deposits, tuple(Mark(*mark) for mark in ahead), tuple(payments))
            for address, [reached, small_transfers, deposits, ahead, payments] in saved["addresses"].items()
        }

        return cls(saved["slot"], addresses)

    @property
    def cursor(self) -> Cursor:
        return json.dumps({"slot": self.slot, "addresses": {address: astuple(progress) for address, progress in self.addresses.items()}})
