import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.chain_state import lock_chain_state
from cambista.db.collections import note_collection, read_next_collectable
from cambista.db.payments import insert_collection
from cambista.db.swaps import lock_swap
from cambista.domain.collection import CollectionTries

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID

    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.collection import Collectable, CollectionLimits
    from cambista.domain.deposit_limits import DepositLimits
    from cambista.services.network_context import NetworkContext

logger = logging.getLogger(__name__)


class Collections:
    def __init__(self, context: NetworkContext, limits: CollectionLimits, deposit_limits: DepositLimits) -> None:
        self._context = context
        self._limits = limits
        self._deposit_limits = deposit_limits
        self._unanswered: list[UUID] = []

    async def run_once(self) -> None:
        async with self._context.database.connection() as connection:
            collectable = await self._next(connection)

        if collectable is None:
            self._unanswered.clear()
            return

        try:
            balance = await self._context.answer(self._context.network.balance(collectable.address))
        except Exception:
            self._unanswered.append(collectable.swap_id)
            raise

        async with self._context.database.connection() as connection, connection.transaction():
            await lock_chain_state(connection, self._context.asset)
            await lock_swap(connection, collectable.swap_id)

            if await self._next(connection) != collectable:
                return

            payment_id = await self._queue(connection, collectable, balance)
            await note_collection(connection, collectable.swap_id, payment_id, self._context.clock())

    async def _queue(self, connection: PoolConnectionProxy, collectable: Collectable, balance: Decimal) -> int | None:
        amount = collectable.amount(balance)

        if amount is None:
            logger.warning("%s holds %s %s, so nothing is collected from it", collectable.address, balance, self._context.asset)

            return None

        to_address = self._context.network.payout_address()
        payment_id = await insert_collection(connection, collectable.swap_id, self._context.asset, to_address, amount)

        if (more := amount - collectable.settled) > 0:
            logger.warning("%s holds %s %s more than the main deposit, all collected", collectable.address, more, self._context.asset)

        if (left := balance - amount) > 0:
            logger.warning(
                "%s holds %s %s beside the main deposit, not collected because a deposit of its swap was lost and may come back",
                collectable.address,
                left,
                self._context.asset,
            )

        return payment_id

    async def _next(self, connection: PoolConnectionProxy) -> Collectable | None:
        now = self._context.clock()
        tries = CollectionTries(self._limits.tries, now - timedelta(seconds=self._limits.retry_seconds), self._unanswered)

        return await read_next_collectable(connection, self._context.asset, now, tries, self._deposit_limits)
