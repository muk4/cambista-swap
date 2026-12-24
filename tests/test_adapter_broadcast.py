from typing import TYPE_CHECKING

import pytest
from test_adapter_balance import AMOUNT, MOST_BLOCKS

from cambista.chains.base import Transfer, TxKind

if TYPE_CHECKING:
    from controlled_network import ControlledNetwork

pytestmark = [pytest.mark.anyio, pytest.mark.both_modes]


async def test_sending_a_transaction_the_network_already_has_is_no_refusal_and_moves_the_money_once(network: ControlledNetwork) -> None:
    receiver = network.deposit_address(1)
    before = await network.balance(receiver)
    tx = await network.sign(Transfer(None, receiver, AMOUNT))
    await network.broadcast(tx)

    for _ in range(MOST_BLOCKS):
        await network.broadcast(tx)

        if (await network.tx_state(tx)).kind is TxKind.CONFIRMED:
            break

        network.mine()

    await network.broadcast(tx)
    network.mine()

    assert (await network.tx_state(tx)).kind is TxKind.CONFIRMED
    assert await network.balance(receiver) - before == AMOUNT
