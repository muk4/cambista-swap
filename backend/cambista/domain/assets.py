from dataclasses import dataclass


@dataclass(frozen=True)
class Asset:
    code: str
    decimals: int
    chain: str
    network: str
    confirmations: int
    explorer: str
