import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, override

from interfering_network import InterferingNetwork
from swapping import REFUND_ETH, SOL_TO_ETH

from cambista.chains.base import ProviderUnavailableError, TxState

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from interfering_network import Interference
    from stage import Copy, Stage

    from cambista.chains.base import ChainAdapter, SignedTx, Transfer, TxKind

MINUTE = 60
HOUR = 3600
NETWORK_CALLS = ("check_testnet", "find_deposits", "deposit_state", "sign", "broadcast", "tx_state")
OTHER_ETH = "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359"
THIRD_ETH = "0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb"
TO_OTHER_ETH = {**SOL_TO_ETH, "payout_address": OTHER_ETH}
TO_THIRD_ETH = {**SOL_TO_ETH, "payout_address": THIRD_ETH}


@dataclass(frozen=True)
class Direction:
    name: str
    open_status: str
    happy_end: str
    queue: Callable[[Stage, Copy], Awaitable[dict[str, str]]]

    @override
    def __str__(self) -> str:
        return self.name


PAYOUT = Direction("payout", "paying_out", "completed", lambda stage, copy: stage.queue_payout(copy, **SOL_TO_ETH))
REFUND = Direction("refund", "refunding", "refunded", lambda stage, copy: stage.queue_refund(copy))


class BreakingNetwork(InterferingNetwork):
    def __init__(self, network: ChainAdapter) -> None:
        super().__init__(network)
        self.broken: dict[str, Exception] = {}
        self.silent_about: set[str] = set()
        self.misread: dict[str, dict[str, object]] = {}
        self.sent: list[str] = []

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._around("sign", lambda: self._sign_or_break(transfer))

    async def _sign_or_break(self, transfer: Transfer) -> SignedTx:
        if transfer.to_address in self.broken:
            raise self.broken[transfer.to_address]

        if transfer.to_address in self.silent_about:
            await asyncio.Event().wait()

        return replace(await self._network.sign(transfer), **self.misread.get(transfer.to_address, {}))

    @override
    async def broadcast(self, tx: SignedTx) -> None:
        self.sent.append(tx.tx_hash)
        await super().broadcast(tx)

    def go_down(self, error: Exception | None = None) -> None:
        self.before |= dict.fromkeys(NETWORK_CALLS, failing(error or ProviderUnavailableError("no answer")))

    def come_back(self) -> None:
        self.before.clear()
        self.broken.clear()


def failing(error: Exception) -> Interference:
    async def fail() -> None:
        raise error

    return fail


@asynccontextmanager
async def breaking(stage: Stage, **broken: Exception) -> AsyncGenerator[tuple[BreakingNetwork, Copy]]:
    network = BreakingNetwork(stage.networks["ETH"])
    network.broken |= broken

    async with stage.copy(ETH=network) as copy:
        yield network, copy


async def wait_out(stage: Stage, copy: Copy, *waits: int) -> None:
    await copy.pay_out("ETH")

    for wait in waits:
        stage.clock.advance(wait)
        await copy.pay_out("ETH")


async def let_time_pass(stage: Stage, copy: Copy, seconds: int, step: int = 60) -> None:
    for _ in range(seconds // step):
        stage.clock.advance(step)
        await copy.pay_out("ETH")


async def send(stage: Stage, copy: Copy, direction: Direction) -> tuple[dict[str, str], str]:
    swap = await direction.queue(stage, copy)
    await copy.pay_out("ETH")

    return swap, str((await stage.tx_hashes())[0])


async def get_stuck(stage: Stage, copy: Copy, direction: Direction) -> str:
    _, tx_hash = await send(stage, copy, direction)
    await let_time_pass(stage, copy, HOUR + MINUTE)

    return tx_hash


def force(stage: Stage, tx_hash: str, kind: TxKind, confirmations: int = 0) -> None:
    stage.networks["ETH"].forced_states[tx_hash] = TxState(kind, confirmations)


async def assert_paid_out_once(stage: Stage, swap: dict[str, str]) -> None:
    assert await stage.status(swap) == "completed"
    assert list(stage.networks["ETH"].received(REFUND_ETH)) == await stage.tx_hashes()
    assert len(await stage.tx_hashes()) == 1
