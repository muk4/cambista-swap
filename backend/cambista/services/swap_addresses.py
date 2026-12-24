from collections.abc import Collection
from typing import TYPE_CHECKING, override

from cambista.db.payments import read_payments_from

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from cambista.services.network_context import NetworkContext


class SwapAddresses(Collection[str]):
    def __init__(self, context: NetworkContext, addresses: Collection[str]) -> None:
        self._context = context
        self._addresses = addresses

    @override
    def __contains__(self, address: object) -> bool:
        return address in self._addresses

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(self._addresses)

    @override
    def __len__(self) -> int:
        return len(self._addresses)

    async def payments(self) -> Mapping[str, Collection[str]]:
        async with self._context.database.connection() as connection:
            return await read_payments_from(connection, self._context.asset, self._addresses)
