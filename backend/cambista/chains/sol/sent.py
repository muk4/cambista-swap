from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from cambista.chains.base import OtherNetworkDataError

if TYPE_CHECKING:
    from collections.abc import Mapping

NETWORK = "Solana"


@dataclass(frozen=True)
class Sent:
    signature: str
    sender: str
    slot: int
    last_valid_block_height: int

    @classmethod
    def read(cls, chain_data: Mapping[str, str]) -> Self:
        if not {"signature", "from", "slot", "last_valid_block_height"} <= chain_data.keys():
            raise OtherNetworkDataError(NETWORK)

        return cls(chain_data["signature"], chain_data["from"], int(chain_data["slot"]), int(chain_data["last_valid_block_height"]))
