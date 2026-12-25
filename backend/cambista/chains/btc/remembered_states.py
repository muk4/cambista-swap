from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import FOUND_KINDS, TxKind

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cambista.chains.base import TxState
    from cambista.config import BitcoinConfig


@dataclass(frozen=True)
class _Answer:
    state: TxState
    asked_at: float
    unknown_since: float | None


class RememberedStates:
    def __init__(self, now: Callable[[], float], config: BitcoinConfig) -> None:
        self._config = config
        self._now = now
        self._answers: dict[str, _Answer] = {}

    async def of(self, tx_hash: str, ask: Callable[[], Awaitable[TxState]]) -> TxState:
        known = self._answers.get(tx_hash)
        now = self._now()

        if known is not None and now - known.asked_at < self._lasts(known, now):
            return known.state

        state = await ask()
        unknown_since = None

        if state.kind is TxKind.UNKNOWN:
            unknown_since = now if known is None or known.unknown_since is None else known.unknown_since

        self._answers = {key: answer for key, answer in self._answers.items() if now - answer.asked_at < self._config.kept_seconds}
        self._answers[tx_hash] = _Answer(state, now, unknown_since)

        return state

    def is_on_the_network(self, tx_hash: str) -> bool:
        known = self._answers.get(tx_hash)

        return known is not None and known.state.kind in FOUND_KINDS and self._now() - known.asked_at < self._config.answer_seconds

    def forget(self, tx_hash: str) -> None:
        self._answers.pop(tx_hash, None)

    def _lasts(self, answer: _Answer, now: float) -> float:
        if answer.unknown_since is None:
            return self._config.answer_seconds

        is_in_doubt = now - answer.unknown_since < self._config.doubt_seconds

        return self._config.doubted_answer_seconds if is_in_doubt else self._config.lost_answer_seconds
