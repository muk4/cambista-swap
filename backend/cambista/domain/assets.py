from dataclasses import dataclass


@dataclass(frozen=True)
class Asset:
    code: str
    decimals: int
    chain: str
    network: str
    confirmations: int
    explorer: str
    ignores_address_case: bool = False

    def same_address(self, address: str) -> str:
        return address.lower() if self.ignores_address_case else address
