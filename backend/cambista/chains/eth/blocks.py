import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cambista.chains.base import ProviderUnavailableError
from cambista.chains.eth.provider import has_text, is_list, is_record, quantity

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cambista.chains.eth.provider import EthereumProvider


TRANSACTION_FIELDS = ("hash", "from", "nonce", "value")


@dataclass(frozen=True)
class Block:
    number: int
    hash: str
    parent_hash: str
    time: int
    transactions: list[Mapping[str, Any]]


class EthereumBlocks:
    def __init__(self, provider: EthereumProvider, required_confirmations: int) -> None:
        self._provider = provider
        self.required_confirmations = required_confirmations

    async def head(self) -> int:
        return await self._provider.number("eth_blockNumber")

    async def last_settled(self) -> int:
        return max(0, await self.head() - self.required_confirmations + 1)

    async def read(self, number: int) -> Block:
        found = await self._ask(number, with_transactions=True)

        answered = found.get("transactions")
        listed = answered if is_list(answered) else [None]
        transactions = [one for one in listed if is_record(one) and has_text(one, TRANSACTION_FIELDS)]

        if len(transactions) < len(listed):
            message = f"The provider answered with unreadable transactions of block {number}"
            raise ProviderUnavailableError(message)

        return Block(number, found["hash"], found["parentHash"], quantity(found["timestamp"]), transactions)

    async def are_built_on(self, number: int, block_hash: str) -> bool:
        numbers = range(number + 1, number + self.required_confirmations)
        later = await asyncio.gather(*(self._ask(later, with_transactions=False) for later in numbers))
        hashes = [block_hash, *(block["hash"] for block in later)]

        return all(block["parentHash"] == parent_hash for block, parent_hash in zip(later, hashes, strict=False))

    async def _ask(self, number: int, *, with_transactions: bool) -> Mapping[str, Any]:
        found = await self._provider.record("eth_getBlockByNumber", hex(number), with_transactions)

        if found is None:
            message = f"The provider does not have block {number} yet"
            raise ProviderUnavailableError(message)

        return found
