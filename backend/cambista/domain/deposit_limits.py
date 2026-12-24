from dataclasses import dataclass


@dataclass(frozen=True)
class DepositLimits:
    confirm_seconds: float
    counted_silence_seconds: float
    gone_seconds: float
    lost_check_seconds: float
    further_deposits: int
