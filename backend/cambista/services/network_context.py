import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import ProviderUnavailableError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from cambista.chains.base import ChainAdapter
    from cambista.db.database import Database
    from cambista.domain.offer import Offer

NO_ANSWER = (ProviderUnavailableError, TimeoutError, ConnectionError)


@dataclass(frozen=True)
class NetworkContext:
    asset: str
    network: ChainAdapter
    timeout_seconds: float
    database: Database
    offer: Offer
    clock: Callable[[], datetime]

    @property
    def required_confirmations(self) -> int:
        return self.offer.asset(self.asset).confirmations

    async def answer[Answer](self, call: Awaitable[Answer]) -> Answer:
        async with asyncio.timeout(self.timeout_seconds):
            return await call
