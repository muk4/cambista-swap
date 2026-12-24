from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from cambista.chains.base import Transfer, TxKind
from cambista.config import OFFER

if TYPE_CHECKING:
    from controlled_network import ControlledNetwork

pytestmark = [pytest.mark.anyio, pytest.mark.both_modes]

AMOUNT = Decimal("0.01")
MOST_BLOCKS = 100


@pytest.fixture(params=[asset.code for asset in OFFER.assets])
def network(networks: dict[str, ControlledNetwork], request: pytest.FixtureRequest) -> ControlledNetwork:
    return networks[request.param]


async def changes_once_confirmed(network: ControlledNetwork, transfer: Transfer, addresses: list[str]) -> tuple[Decimal, list[Decimal]]:
    before = [await network.balance(address) for address in addresses]
    tx = await network.sign(transfer)
    await network.broadcast(tx)
    seen: list[TxKind] = []

    for _ in range(MOST_BLOCKS):
        kind = (await network.tx_state(tx)).kind
        now = [await network.balance(address) for address in addresses]

        if (await network.tx_state(tx)).kind is kind:
            seen.append(kind)

            if kind is TxKind.CONFIRMED:
                assert len(seen) > 1

                return tx.amount, [after - balance for after, balance in zip(now, before, strict=True)]

            assert now == before

        network.mine()

    pytest.fail(f"The transfer was not confirmed in {MOST_BLOCKS} blocks")


async def test_a_payout_changes_the_balances_at_the_moment_it_is_confirmed(network: ControlledNetwork) -> None:
    receiver = network.deposit_address(1)
    sent, (wallet, received) = await changes_once_confirmed(network, Transfer(None, receiver, AMOUNT), [network.payout_address(), receiver])

    assert sent == received == AMOUNT
    assert wallet <= -AMOUNT


async def test_a_refund_leaves_the_deposit_address_at_the_moment_it_is_confirmed_and_never_the_payout_wallet(network: ControlledNetwork) -> None:
    sender, receiver = network.deposit_address(1), network.deposit_address(2)
    network.pay(sender, AMOUNT)

    for _ in range(MOST_BLOCKS):
        if await network.balance(sender) == AMOUNT:
            break

        network.mine()

    sent, (wallet, left, received) = await changes_once_confirmed(
        network, Transfer(1, receiver, AMOUNT), [network.payout_address(), sender, receiver]
    )

    assert (wallet, left, received) == (0, -AMOUNT, sent)
    assert 0 < sent < AMOUNT
