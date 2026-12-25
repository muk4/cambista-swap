import secrets
from typing import TYPE_CHECKING

from bdkpython import Address, Script

if TYPE_CHECKING:
    from bdkpython import Network

PAY_TO_KEY_HASH = b"\x00\x14"
KEY_HASH_BYTES = 20


def unused_address(network: Network) -> str:
    return str(Address.from_script(Script(PAY_TO_KEY_HASH + secrets.token_bytes(KEY_HASH_BYTES)), network))
