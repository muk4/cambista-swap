import asyncio
import contextlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    from cambista.chains.base import ChainAdapter, Cursor, Deposit, SignedTx, Transfer, TxState

type Interference = Callable[[], Awaitable[None]]


class Crash(BaseException):
    pass


async def crash() -> None:
    raise Crash


def meeting(copies: int) -> Interference:
    barrier = asyncio.Barrier(copies)

    async def meet() -> None:
        with contextlib.suppress(TimeoutError, asyncio.BrokenBarrierError):
            async with asyncio.timeout(1):
                await barrier.wait()

    return meet


class InterferingNetwork:
    def __init__(self, network: ChainAdapter) -> None:
        self._network = network
        self.before: dict[str, Interference] = {}
        self.after: dict[str, Interference] = {}
        self.calls: list[str] = []

    def is_valid_address(self, address: str) -> bool:
        return self._network.is_valid_address(address)

    def deposit_address(self, index: int) -> str:
        return self._network.deposit_address(index)

    async def check_testnet(self) -> None:
        await self._around("check_testnet", self._network.check_testnet)

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> tuple[list[Deposit], Cursor]:
        return await self._around("find_deposits", lambda: self._network.find_deposits(addresses, cursor))

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return await self._around("deposit_state", lambda: self._network.deposit_state(deposit))

    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._around("sign", lambda: self._network.sign(transfer))

    async def broadcast(self, tx: SignedTx) -> None:
        await self._around("broadcast", lambda: self._network.broadcast(tx))

    async def tx_state(self, tx: SignedTx) -> TxState:
        return await self._around("tx_state", lambda: self._network.tx_state(tx))

    async def _around[Answer](self, name: str, call: Callable[[], Awaitable[Answer]]) -> Answer:
        self.calls.append(name)

        if name in self.before:
            await self.before[name]()

        answer = await call()

        if name in self.after:
            await self.after[name]()

        return answer
