from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from test_adapter_balance import MOST_BLOCKS, NETWORKS

from cambista.chains.base import Transfer, TxKind

if TYPE_CHECKING:
    from collections.abc import Callable

    from test_adapter_balance import RunningNetwork

pytestmark = pytest.mark.anyio

AMOUNT = Decimal("0.01")


@pytest.mark.parametrize("start", NETWORKS.values(), ids=NETWORKS)
async def test_sending_a_transaction_the_network_already_has_is_no_refusal_and_moves_the_money_once(start: Callable[[], RunningNetwork]) -> None:
    network = start()
    adapter = network.adapter
    receiver = adapter.deposit_address(1)
    before = await adapter.balance(receiver)
    tx = await adapter.sign(Transfer(None, receiver, AMOUNT))

    for _ in range(MOST_BLOCKS):
        await adapter.broadcast(tx)

        if (await adapter.tx_state(tx)).kind is TxKind.CONFIRMED:
            break

        await network.next_block()

    await adapter.broadcast(tx)
    await network.next_block()

    assert (await adapter.tx_state(tx)).kind is TxKind.CONFIRMED
    assert await adapter.balance(receiver) - before == AMOUNT
