from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import OtherNetworkDataError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cambista.chains.base import Cursor

NETWORK = "Bitcoin"
MARK = "bitcoin"


@dataclass(frozen=True, order=True)
class Outpoint:
    tx_hash: str
    output: int


@dataclass(frozen=True)
class Spent:
    tx_hash: str
    coins: tuple[Outpoint, ...]

    @property
    def chain_data(self) -> dict[str, str]:
        return {"tx": self.tx_hash, "spends": " ".join(f"{coin.tx_hash}:{coin.output}" for coin in self.coins)}

    @classmethod
    def read(cls, chain_data: Mapping[str, str]) -> Spent:
        if not {"tx", "spends"} <= chain_data.keys():
            raise OtherNetworkDataError(NETWORK)

        coins = (coin.partition(":") for coin in chain_data["spends"].split())

        return cls(chain_data["tx"], tuple(Outpoint(tx_hash, int(output)) for tx_hash, _, output in coins))


def cursor_after(copy: str, number: int) -> Cursor:
    return f"{MARK}:{copy}:{number}"


def check_cursor(cursor: Cursor | None) -> None:
    if cursor is not None and not cursor.startswith(f"{MARK}:"):
        raise OtherNetworkDataError(NETWORK)
