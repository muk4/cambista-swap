from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class DepositLimits:
    confirm_seconds: float
    counted_silence_seconds: float
    gone_seconds: float
    lost_check_seconds: float
    further_deposits: int
    watch_margin_seconds: float
    unread_alarm_seconds: float
    unread_seconds: float
    unread_break_seconds: float

    @property
    def watch_margin(self) -> timedelta:
        return timedelta(seconds=self.watch_margin_seconds)

    @property
    def longest_unread(self) -> timedelta:
        return timedelta(seconds=self.unread_seconds)

    @property
    def longest_unread_break(self) -> timedelta:
        return timedelta(seconds=self.unread_break_seconds)

    @property
    def unread_alarm(self) -> timedelta:
        return timedelta(seconds=self.unread_alarm_seconds)
