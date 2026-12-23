import re

from eth_utils.address import is_checksum_address

SHAPE = re.compile(r"0x([0-9a-fA-F]{40})")


def is_eth_address(address: str) -> bool:
    found = SHAPE.fullmatch(address)

    if found is None:
        return False

    digits = found[1]

    return digits in (digits.lower(), digits.upper()) or is_checksum_address(address)
