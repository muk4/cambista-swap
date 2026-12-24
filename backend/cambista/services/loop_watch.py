import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.domain.health import HealthCode
from cambista.services.network_context import NO_ANSWER, may_pass_by_itself

if TYPE_CHECKING:
    from cambista.services.health_journal import HealthJournal


@dataclass
class _Pulse:
    network: str
    allowed_seconds: float
    finished_at: float
    succeeded_at: float
    is_unanswered: bool = False


class LoopWatch:
    def __init__(self, journal: HealthJournal, silence_seconds: float) -> None:
        self._journal = journal
        self._silence_seconds = silence_seconds
        self._pulses: dict[str, _Pulse] = {}

    def expect(self, name: str, network: str, delay_seconds: float, interval_seconds: float) -> None:
        first_pass = asyncio.get_running_loop().time() + delay_seconds
        self._pulses[name] = _Pulse(network, self._silence_seconds + interval_seconds, first_pass, first_pass)

    def succeeded(self, name: str) -> None:
        pulse = self._pulses[name]
        pulse.finished_at = pulse.succeeded_at = asyncio.get_running_loop().time()
        pulse.is_unanswered = False

    async def failed(self, name: str, error: Exception) -> None:
        pulse = self._pulses[name]
        pulse.finished_at = asyncio.get_running_loop().time()
        pulse.is_unanswered = isinstance(error, NO_ANSWER)

        if not may_pass_by_itself(error):
            await self._journal.note(HealthCode.UNHANDLED_ERROR, pulse.network)

    async def stopped(self, name: str) -> None:
        await self._journal.note(HealthCode.LOOP_STOPPED, self._pulses[name].network)

    async def note_silent(self) -> None:
        now = asyncio.get_running_loop().time()

        for pulse in list(self._pulses.values()):
            limit = now - pulse.allowed_seconds

            if pulse.succeeded_at >= limit:
                continue

            is_waiting_for_the_network = pulse.finished_at >= limit and pulse.is_unanswered and pulse.network
            await self._journal.note(HealthCode.PROVIDER_DOWN if is_waiting_for_the_network else HealthCode.LOOP_STOPPED, pulse.network)
