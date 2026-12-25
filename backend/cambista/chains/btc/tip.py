import time
from typing import TYPE_CHECKING

from cambista.chains.btc.answers import BLOCK

if TYPE_CHECKING:
    from cambista.chains.btc.answers import Block
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig


class Tip:
    def __init__(self, provider: BitcoinProvider, config: BitcoinConfig) -> None:
        self._provider = provider
        self._config = config
        self._hash: str | None = None
        self._block: Block | None = None
        self._highest = 0

    @property
    def is_current(self) -> bool:
        block = self._block

        return block is not None and block.height >= self._highest and time.time() - block.time <= self._config.newest_block_seconds

    async def read(self) -> None:
        tip_hash = await self._provider.text("/blocks/tip/hash")

        if tip_hash != self._hash:
            await self._provider.check_genesis()
            self._block = await self._provider.ask(BLOCK, f"/block/{tip_hash}")
            self._hash = tip_hash
            self._highest = max(self._highest, self._block.height)
