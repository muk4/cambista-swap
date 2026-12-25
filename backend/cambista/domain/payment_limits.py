from dataclasses import dataclass


@dataclass(frozen=True)
class PaymentLimits:
    retry_waits_seconds: tuple[float, ...]
    confirm_seconds: float
    counted_silence_seconds: float
    refusals: int
    unanswered_seconds: float
    recent_payouts: int
