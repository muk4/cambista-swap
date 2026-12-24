from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cambista.chains.base import Cursor


class OtherNetworkDataError(Exception):
    def __init__(self) -> None:
        super().__init__("The database has data saved by the in-memory Ethereum network, so use an empty database")


def read_cursor(cursor: Cursor) -> tuple[int, str]:
    number, _, block_hash = cursor.partition(":")

    if not number.isdecimal() or (block_hash and not block_hash.startswith("0x")):
        raise OtherNetworkDataError

    return int(number), block_hash


def read_sender_and_nonce(chain_data: Mapping[str, str]) -> tuple[str, int]:
    if not {"from", "nonce"} <= chain_data.keys():
        raise OtherNetworkDataError

    return chain_data["from"], int(chain_data["nonce"])
