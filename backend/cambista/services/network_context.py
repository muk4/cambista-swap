import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import ProviderUnavailableError
from cambista.db.database import TRY_AGAIN_LATER
from cambista.domain.health import HealthCode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from cambista.chains.base import ChainAdapter
    from cambista.db.database import Database
    from cambista.domain.offer import Offer
    from cambista.services.health_journal import HealthJournal

NO_ANSWER = (ProviderUnavailableError, TimeoutError, ConnectionError)


def may_pass_by_itself(error: Exception) -> bool:
    return isinstance(error, (*NO_ANSWER, *TRY_AGAIN_LATER))


@dataclass(frozen=True)
class NetworkContext:
    asset: str
    network: ChainAdapter
    timeout_seconds: float
    database: Database
    offer: Offer
    clock: Callable[[], datetime]
    journal: HealthJournal

    @property
    def required_confirmations(self) -> int:
        return self.offer.asset(self.asset).confirmations

    async def answer[Answer](self, call: Awaitable[Answer]) -> Answer:
        async with asyncio.timeout(self.timeout_seconds):
            return await call

    async def note_unhandled(self, error: Exception) -> None:
        if not may_pass_by_itself(error):
            await self.journal.note(HealthCode.UNHANDLED_ERROR, self.asset)
