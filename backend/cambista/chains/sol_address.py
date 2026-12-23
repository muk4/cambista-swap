from solders.pubkey import Pubkey


def is_sol_address(address: str) -> bool:
    try:
        Pubkey.from_string(address)
    except ValueError:
        return False

    return True
