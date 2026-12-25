from bdkpython import Address, AddressParseError, Network


def is_btc_address(address: str, network: str = "signet") -> bool:
    try:
        Address(address, Network[network.upper()])
    except AddressParseError:
        return False

    return True
