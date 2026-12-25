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
    prefixes_ignoring_case: tuple[str, ...] = ()

    def same_address(self, address: str) -> str:
        lowered = address.lower()

        return lowered if self.ignores_address_case or lowered.startswith(self.prefixes_ignoring_case) else address
