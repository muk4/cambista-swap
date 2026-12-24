from typing import TYPE_CHECKING

from cambista.chains.eth.provider import quantity
from cambista.chains.eth.saved_data import read_sender_and_nonce

if TYPE_CHECKING:
    from cambista.chains.base import SignedTx
    from cambista.chains.eth.blocks import EthereumBlocks
    from cambista.chains.eth.provider import EthereumProvider


class NonceHistory:
    def __init__(self, provider: EthereumProvider, blocks: EthereumBlocks) -> None:
        self._provider = provider
        self._blocks = blocks

    async def is_used_by_another(self, tx: SignedTx) -> bool:
        sender, nonce = read_sender_and_nonce(tx.chain_data)
        settled = await self._blocks.last_settled()

        if not await self._is_used(sender, nonce, settled):
            return False

        block = await self._blocks.read(await self._block_of(sender, nonce, settled))
        users = [
            transaction["hash"]
            for transaction in block.transactions
            if transaction["from"].lower() == sender.lower() and quantity(transaction["nonce"]) == nonce
        ]

        return bool(users) and tx.tx_hash not in users and await self._blocks.are_built_on(block.number, block.hash)

    async def _block_of(self, sender: str, nonce: int, settled: int) -> int:
        used, step = settled, 1

        while used > 0 and await self._is_used(sender, nonce, max(0, used - step)):
            used = max(0, used - step)
            step *= 2

        unused = max(0, used - step)

        while used - unused > 1:
            middle = (used + unused) // 2

            if await self._is_used(sender, nonce, middle):
                used = middle
            else:
                unused = middle

        return used

    async def _is_used(self, sender: str, nonce: int, block: int) -> bool:
        return await self._provider.number("eth_getTransactionCount", sender, hex(block)) > nonce
