from typing import TYPE_CHECKING

from cambista.chains.base import OtherNetworkDataError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cambista.chains.base import Cursor

NETWORK = "Ethereum"


def read_cursor(cursor: Cursor) -> tuple[int, str, int | None]:
    number, _, block = cursor.partition(":")
    block_hash, _, block_time = block.partition(":")

    if not number.isdecimal() or (block_hash and not block_hash.startswith("0x")):
        raise OtherNetworkDataError(NETWORK)

    return int(number), block_hash, int(block_time) if block_time else None


def read_sender_and_nonce(chain_data: Mapping[str, str]) -> tuple[str, int]:
    if not {"from", "nonce"} <= chain_data.keys():
        raise OtherNetworkDataError(NETWORK)

    return chain_data["from"], int(chain_data["nonce"])
