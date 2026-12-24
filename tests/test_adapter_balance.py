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
MOST_BLOCKS = 100


@dataclass(frozen=True)
class RunningNetwork:
    adapter: ChainAdapter
    next_block: Callable[[], Awaitable[None]]
    pay: Callable[[str, Decimal], Awaitable[None]]


def in_memory(asset: str) -> RunningNetwork:
    network = memory_networks()[asset]

    async def mine() -> None:
        network.mine()

    async def pay(address: str, amount: Decimal) -> None:
        network.pay(address, amount)

    return RunningNetwork(network, mine, pay)


NETWORKS = {
    "ETH in memory": lambda: in_memory("ETH"),
    "SOL in memory": lambda: in_memory("SOL"),
}


@pytest.fixture(params=NETWORKS)
def network(request: pytest.FixtureRequest) -> RunningNetwork:
    return NETWORKS[request.param]()


async def changes_once_confirmed(network: RunningNetwork, transfer: Transfer, addresses: list[str]) -> tuple[Decimal, list[Decimal]]:
    adapter = network.adapter
    before = [await adapter.balance(address) for address in addresses]
    tx = await adapter.sign(transfer)
    await adapter.broadcast(tx)
    seen: list[TxKind] = []

    for _ in range(MOST_BLOCKS):
        kind = (await adapter.tx_state(tx)).kind
        now = [await adapter.balance(address) for address in addresses]

        if (await adapter.tx_state(tx)).kind is kind:
            seen.append(kind)

            if kind is TxKind.CONFIRMED:
                assert len(seen) > 1

                return tx.amount, [after - balance for after, balance in zip(now, before, strict=True)]

            assert now == before

        await network.next_block()

    pytest.fail(f"The transfer was not confirmed in {MOST_BLOCKS} blocks")


async def test_a_payout_changes_the_balances_at_the_moment_it_is_confirmed(network: RunningNetwork) -> None:
    receiver = network.adapter.deposit_address(1)
    sent, (wallet, received) = await changes_once_confirmed(network, Transfer(None, receiver, AMOUNT), [network.adapter.payout_address(), receiver])

    assert sent == received == AMOUNT
    assert wallet <= -AMOUNT


async def test_a_refund_leaves_the_deposit_address_at_the_moment_it_is_confirmed_and_never_the_payout_wallet(network: RunningNetwork) -> None:
    adapter = network.adapter
    sender, receiver = adapter.deposit_address(1), adapter.deposit_address(2)
    await network.pay(sender, AMOUNT)

    for _ in range(MOST_BLOCKS):
        if await adapter.balance(sender) == AMOUNT:
            break

        await network.next_block()

    sent, (wallet, left, received) = await changes_once_confirmed(
        network, Transfer(1, receiver, AMOUNT), [adapter.payout_address(), sender, receiver]
    )

    assert (wallet, left, received) == (0, -AMOUNT, sent)
    assert 0 < sent < AMOUNT
