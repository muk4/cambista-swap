import asyncio
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cambista.chains.base import Deposit, ProviderUnavailableError, Reading
from cambista.chains.eth.provider import quantity
from cambista.chains.eth.saved_data import read_cursor
from cambista.chains.eth.wei import from_wei

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from cambista.chains.base import Cursor
    from cambista.chains.eth.blocks import Block, EthereumBlocks
    from cambista.chains.eth.provider import EthereumProvider
    from cambista.config import EthereumConfig

SUCCESS = "0x1"
UNKNOWN_HASH = ""


@dataclass
class _Progress:
    number: int
    block_hash: str
    block_time: int | None = None
    found: list[Deposit] = field(default_factory=list[Deposit])

    @property
    def cursor(self) -> Cursor:
        return f"{self.number}:{self.block_hash}:{self.block_time or ''}"


class DepositReader:
    def __init__(self, provider: EthereumProvider, blocks: EthereumBlocks, config: EthereumConfig) -> None:
        self._provider = provider
        self._blocks = blocks
        self._config = config

    async def read(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        progress: _Progress | None = None
        head, start = 0, ""
        watched = {address.lower(): address for address in addresses}

        try:
            async with asyncio.timeout(self._config.call_seconds):
                head = await self._blocks.head()
                progress = self._start(cursor, head)
                start = progress.cursor

                while progress.number < head:
                    await self._read_next(progress, head, watched)
        except (ProviderUnavailableError, TimeoutError) as error:
            if progress is None or progress.cursor == start:
                message = f"No block was read: {str(error) or 'the provider did not answer in time'}"
                raise ProviderUnavailableError(message) from None

        return Reading(progress.found, progress.cursor, is_complete=progress.number == head and self._is_recent(progress.block_time))

    def _is_recent(self, block_time: int | None) -> bool:
        return block_time is not None and time.time() - block_time <= self._config.newest_block_seconds

    def _start(self, cursor: Cursor | None, head: int) -> _Progress:
        if cursor is None:
            return _Progress(max(0, head - self._config.first_read_blocks), UNKNOWN_HASH)

        return _Progress(*read_cursor(cursor))

    async def _read_next(self, progress: _Progress, head: int, watched: Mapping[str, str]) -> None:
        numbers = range(progress.number + 1, min(head, progress.number + self._config.blocks_at_once) + 1)

        for block in await asyncio.gather(*map(self._blocks.read, numbers)):
            if progress.block_hash not in {UNKNOWN_HASH, block.parent_hash}:
                progress.number = max(0, progress.number - self._blocks.required_confirmations)
                progress.block_hash, progress.block_time = UNKNOWN_HASH, None

                return

            progress.found += await self._deposits_in(block, watched)
            progress.number, progress.block_hash, progress.block_time = block.number, block.hash, block.time

    async def _deposits_in(self, block: Block, watched: Mapping[str, str]) -> list[Deposit]:
        transfers = [
            Deposit(watched[receiver], transaction["hash"], from_wei(value))
            for transaction in block.transactions
            if (receiver := str(transaction.get("to")).lower()) in watched and (value := quantity(transaction["value"])) > 0
        ]
        succeeded = await asyncio.gather(*(self._has_succeeded(transfer, block) for transfer in transfers))

        return [transfer for transfer, has_succeeded in zip(transfers, succeeded, strict=True) if has_succeeded]

    async def _has_succeeded(self, transfer: Deposit, block: Block) -> bool:
        receipt = await self._provider.record("eth_getTransactionReceipt", transfer.tx_hash)

        if receipt is None or receipt["blockHash"] != block.hash:
            message = f"The provider does not know yet how {transfer.tx_hash} ended"
            raise ProviderUnavailableError(message)

        return receipt["status"] == SUCCESS
