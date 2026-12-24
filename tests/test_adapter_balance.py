from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from cambista.chains.base import Transfer, TxKind
from cambista.main import memory_networks

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cambista.chains.base import ChainAdapter

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")
MOST_STEPS = 100


@dataclass(frozen=True)
class RunningNetwork:
    adapter: ChainAdapter
    next_block: Callable[[], Awaitable[None]]


def in_memory(asset: str) -> RunningNetwork:
    network = memory_networks()[asset]

    async def mine() -> None:
        network.mine()

    return RunningNetwork(network, mine)


NETWORKS = {
    "ETH in memory": lambda: in_memory("ETH"),
    "SOL in memory": lambda: in_memory("SOL"),
}


@pytest.fixture(params=NETWORKS)
def network(request: pytest.FixtureRequest) -> RunningNetwork:
    return NETWORKS[request.param]()


async def test_the_balance_changes_at_the_moment_the_transfer_is_confirmed(network: RunningNetwork) -> None:
    adapter = network.adapter
    sender, receiver = adapter.payout_address(), adapter.deposit_address(1)
    before = await adapter.balance(sender), await adapter.balance(receiver)
    tx = await adapter.sign(Transfer(receiver, AMOUNT))
    await adapter.broadcast(tx)
    seen: list[TxKind] = []

    for _ in range(MOST_STEPS):
        kind = (await adapter.tx_state(tx)).kind
        now = await adapter.balance(sender), await adapter.balance(receiver)

        if (await adapter.tx_state(tx)).kind is kind:
            seen.append(kind)

            if kind is TxKind.CONFIRMED:
                assert now[0] <= before[0] - AMOUNT
                assert now[1] == before[1] + AMOUNT
                break

            assert now == before

        await network.next_block()

    assert seen[0] is not TxKind.CONFIRMED
    assert seen[-1] is TxKind.CONFIRMED
