import re

from solders.pubkey import Pubkey

SHAPE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")


def is_sol_address(address: str) -> bool:
    if SHAPE.fullmatch(address) is None:
        return False

    try:
        Pubkey.from_string(address)
    except ValueError:
        return False

    return True
