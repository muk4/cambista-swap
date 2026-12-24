from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from cambista.domain.payment_limits import PaymentLimits


@dataclass(frozen=True)
class ConfirmWindow:
    deadline: datetime
    answered_at: datetime
    refusals: int = 0


def without_silence(window: ConfirmWindow, at: datetime, counted_silence_seconds: float) -> ConfirmWindow:
    silence = at - window.answered_at
    not_counted = max(timedelta(0), silence - timedelta(seconds=counted_silence_seconds))

    return replace(window, deadline=window.deadline + not_counted, answered_at=max(at, window.answered_at))


def after_answer(limits: PaymentLimits, window: ConfirmWindow | None, at: datetime, *, is_in_block: bool) -> ConfirmWindow:
    if window is None or is_in_block:
        return ConfirmWindow(at + timedelta(seconds=limits.confirm_seconds), at)

    return without_silence(window, at, limits.counted_silence_seconds)


def is_over(limits: PaymentLimits, window: ConfirmWindow, at: datetime) -> bool:
    return at >= window.deadline or window.refusals >= limits.refusals
