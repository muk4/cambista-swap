from typing import TYPE_CHECKING

from cambista.chains.base import RejectedError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cambista.config import BitcoinConfig


class Sendings:
    def __init__(self, now: Callable[[], float], config: BitcoinConfig) -> None:
        self._now = now
        self._answers: dict[str, tuple[float, str | None]] = {}
        self._config = config

    async def send(self, tx_hash: str, send: Callable[[], Awaitable[str | None]]) -> None:
        now = self._now()
        self._answers = {key: answer for key, answer in self._answers.items() if now - answer[0] < self._config.answer_seconds}

        if tx_hash not in self._answers:
            self._answers[tx_hash] = (now, await send())

        refusal = self._answers[tx_hash][1]

        if refusal is not None:
            raise RejectedError(refusal)
