from dataclasses import dataclass
from enum import StrEnum


class HealthCode(StrEnum):
    BALANCE_UNKNOWN = "BALANCE_UNKNOWN"
    LOOP_STOPPED = "LOOP_STOPPED"
    PROVIDER_DOWN = "PROVIDER_DOWN"
    QUEUE_STUCK = "QUEUE_STUCK"
    RATES_STALE = "RATES_STALE"
    SWAP_FAILED = "SWAP_FAILED"
    UNHANDLED_ERROR = "UNHANDLED_ERROR"


@dataclass(frozen=True, order=True)
class Problem:
    code: str
    network: str = ""

    def __str__(self) -> str:
        return f"{self.code} {self.network}".rstrip()
