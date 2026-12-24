from datetime import UTC, datetime, timedelta

import pytest

from cambista.config import PAYMENT_LIMITS
from cambista.domain.confirm_window import ConfirmWindow, after_answer, is_over, without_silence

START = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
HOUR = 3600


def later(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def answered_every(step: int, until: int, window: ConfirmWindow | None = None) -> ConfirmWindow:
    for seconds in range(0, until + 1, step):
        window = after_answer(PAYMENT_LIMITS, window, later(seconds), is_in_block=False)

    assert window is not None

    return window


def test_the_limits_come_from_the_requirements() -> None:
    assert PAYMENT_LIMITS.retry_waits_seconds == (60, 600, 3600)
    assert PAYMENT_LIMITS.confirm_seconds == HOUR


@pytest.mark.parametrize("step", [5, 60])
def test_the_hour_starts_with_the_first_answer_and_is_over_after_exactly_an_hour(step: int) -> None:
    window = answered_every(step, HOUR)

    assert window.deadline == later(HOUR)
    assert not is_over(PAYMENT_LIMITS, window, later(HOUR - 1))
    assert is_over(PAYMENT_LIMITS, window, later(HOUR))


def test_a_silence_counts_only_up_to_a_minute() -> None:
    window = after_answer(PAYMENT_LIMITS, answered_every(60, 1800), later(1800 + 5 * HOUR), is_in_block=False)

    assert window == ConfirmWindow(later(6 * HOUR - 60), later(1800 + 5 * HOUR))


@pytest.mark.parametrize("silence", [1, 60, 61, HOUR, 30 * 24 * HOUR])
def test_a_window_that_is_over_stays_over_whatever_the_silence(silence: float) -> None:
    window = without_silence(ConfirmWindow(START, START), later(silence), 60)

    assert window.deadline < window.answered_at == later(silence)


def test_an_answer_older_than_the_last_one_changes_nothing() -> None:
    window = answered_every(60, 1800)

    assert after_answer(PAYMENT_LIMITS, window, later(1700), is_in_block=False) == window


def test_a_transaction_in_a_block_gets_a_whole_new_hour() -> None:
    window = after_answer(PAYMENT_LIMITS, answered_every(60, HOUR), later(HOUR), is_in_block=True)

    assert window == ConfirmWindow(later(2 * HOUR), later(HOUR))


def test_enough_refusals_end_the_waiting_before_the_hour() -> None:
    almost, enough = (ConfirmWindow(later(HOUR), START, PAYMENT_LIMITS.refusals - missing) for missing in (1, 0))

    assert [is_over(PAYMENT_LIMITS, window, START) for window in (almost, enough)] == [False, True]
