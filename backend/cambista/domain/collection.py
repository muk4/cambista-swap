from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from decimal import Decimal
    from uuid import UUID


@dataclass(frozen=True)
class CollectionLimits:
    tries: int
    retry_seconds: float
    given_up_check_seconds: float


@dataclass(frozen=True)
class CollectionTries:
    limit: int
    last_before: datetime
    unanswered: Collection[UUID]


@dataclass(frozen=True)
class Collectable:
    swap_id: UUID
    address: str
    settled: Decimal
    has_lost_deposits: bool

    def amount(self, balance: Decimal) -> Decimal | None:
        if self.has_lost_deposits:
            return self.settled if balance >= self.settled else None

        return balance if balance > 0 else None
