import time
from typing import TYPE_CHECKING

from cambista.chains.base import ProviderUnavailableError
from cambista.chains.btc.answers import BLOCK

if TYPE_CHECKING:
    from cambista.chains.btc.answers import Block
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig


class Tip:
    def __init__(self, provider: BitcoinProvider, config: BitcoinConfig) -> None:
        self._provider = provider
        self._config = config
        self._block: Block | None = None
        self._highest = 0
        self._highest_seen_at = provider.now()

    @property
    def is_current(self) -> bool:
        block = self._block

        return block is not None and block.height >= self._highest and abs(time.time() - block.time) <= self._config.newest_block_seconds

    async def read(self) -> None:
        tip_hash = await self._provider.block_hash("/blocks/tip/hash")

        if self._block is None or tip_hash != self._block.block_hash:
            await self._provider.check_genesis()
            self._block = await self._block_of(tip_hash)

        self._remember_the_highest(self._block)

    async def _block_of(self, tip_hash: str) -> Block:
        block = await self._provider.ask(BLOCK, f"/block/{tip_hash}")

        if block.block_hash != tip_hash:
            message = f"The provider answered with the block {block.block_hash} instead of {tip_hash}"
            raise ProviderUnavailableError(message)

        return block

    def _remember_the_highest(self, block: Block) -> None:
        now = self._provider.now()

        if block.height >= self._highest or now - self._highest_seen_at > self._config.newest_block_seconds:
            self._highest = block.height
            self._highest_seen_at = now
