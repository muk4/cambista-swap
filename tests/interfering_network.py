import asyncio
import contextlib
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from decimal import Decimal

    from cambista.chains.base import ChainAdapter, Cursor, Deposit, Reading, SignedTx, Transfer, TxState, WatchedAddresses

type Interference = Callable[[], Awaitable[None]]

NETWORK_CALLS = ("find_deposits", "deposit_state", "sign", "broadcast", "tx_state")
CRASH_POINTS = [(moment, call) for moment in ("before", "after") for call in NETWORK_CALLS]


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


def signing_together(network: ChainAdapter) -> tuple[InterferingNetwork, InterferingNetwork]:
    first, second = InterferingNetwork(network), InterferingNetwork(network)
    first.after["sign"] = second.after["sign"] = meeting(2)

    return first, second


async def never_answers() -> None:
    await asyncio.Event().wait()


async def provider_down() -> None:
    message = "the provider is down"
    raise ConnectionError(message)


def two_meeting_networks(network: ChainAdapter) -> list[InterferingNetwork]:
    networks = [InterferingNetwork(network) for _ in range(2)]

    for call in NETWORK_CALLS:
        networks[0].after[call] = networks[1].after[call] = meeting(2)

    return networks


class InterferingNetwork:
    def __init__(self, network: ChainAdapter) -> None:
        self._network = network
        self.before: dict[str, Interference] = {}
        self.after: dict[str, Interference] = {}
        self.calls: list[str] = []
        self.receivers: list[str] = []
        self.transfers: list[Transfer] = []
        self.outdated_balance: Decimal | None = None
        self.stands_still = False
        self.asks_nothing = False
        self.age_seconds: float = 0

    def is_valid_address(self, address: str) -> bool:
        return self._network.is_valid_address(address)

    def deposit_address(self, index: int) -> str:
        return self._network.deposit_address(index)

    async def check_testnet(self) -> None:
        await self._around("check_testnet", self._network.check_testnet)

    def payout_address(self) -> str:
        return self._network.payout_address()

    async def balance(self, address: str) -> Decimal:
        balance = await self._around("balance", lambda: self._network.balance(address))

        return balance if self.outdated_balance is None else self.outdated_balance

    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        reading = await self._around("find_deposits", lambda: self._network.find_deposits(addresses, cursor))

        if self.asks_nothing:
            return replace(reading, is_current=None)

        if self.stands_still:
            return replace(reading, is_complete=False, is_current=False)

        return replace(reading, age_seconds=self.age_seconds)

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return await self._around("deposit_state", lambda: self._network.deposit_state(deposit))

    async def transfer_fee(self, transfer: Transfer) -> Decimal:
        return await self._around("transfer_fee", lambda: self._network.transfer_fee(transfer))

    async def sign(self, transfer: Transfer) -> SignedTx:
        self.receivers.append(transfer.to_address)
        self.transfers.append(transfer)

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
