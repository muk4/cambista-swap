import logging
from typing import TYPE_CHECKING

from cambista.db.chain_state import lock_chain_state
from cambista.db.collections import note_collection, read_next_collectable
from cambista.db.payments import insert_collection
from cambista.db.swaps import lock_swap

if TYPE_CHECKING:
    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.collection import Collectable, CollectionLimits
    from cambista.services.network_context import NetworkContext

logger = logging.getLogger(__name__)


class Collections:
    def __init__(self, context: NetworkContext, limits: CollectionLimits, further_deposits: int) -> None:
        self._context = context
        self._limits = limits
        self._further_deposits = further_deposits

    async def run_once(self) -> None:
        async with self._context.database.connection() as connection:
            collectable = await self._next(connection)

        if collectable is None:
            return

        balance = await self._context.answer(self._context.network.balance(collectable.address))
        amount = collectable.amount(balance)

        async with self._context.database.connection() as connection, connection.transaction():
            await lock_chain_state(connection, self._context.asset)
            await lock_swap(connection, collectable.swap_id)

            if await self._next(connection) != collectable:
                return

            payment_id = None

            if amount is None:
                logger.warning("%s holds %s %s, so nothing is collected from it", collectable.address, balance, self._context.asset)
            else:
                to_address = self._context.network.payout_address()
                payment_id = await insert_collection(connection, collectable.swap_id, self._context.asset, to_address, amount)

            await note_collection(connection, collectable.swap_id, payment_id, self._context.clock())

    async def _next(self, connection: PoolConnectionProxy) -> Collectable | None:
        return await read_next_collectable(connection, self._context.asset, self._context.clock(), self._limits, self._further_deposits)
