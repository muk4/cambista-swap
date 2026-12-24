from typing import TYPE_CHECKING, override

import pytest
from deposit_steps import PAYOUT_SENT, REFUND_QUEUED, swap_at
from interfering_network import InterferingNetwork

from cambista.chains.base import TxKind, TxState

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from stage import Stage

    from cambista.chains.base import Cursor, Reading, WatchedAddresses

pytestmark = pytest.mark.anyio


class ListeningNetwork(InterferingNetwork):
    addresses: WatchedAddresses

    @override
    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        self.addresses = addresses

        return await super().find_deposits(addresses, cursor)


async def test_a_refund_is_told_to_every_copy_before_it_is_sent(stage: Stage) -> None:
    reading, sending = ListeningNetwork(stage.networks["ETH"]), InterferingNetwork(stage.networks["ETH"])
    told: list[Mapping[str, Collection[str]]] = []

    async def ask_the_other_copy() -> None:
        told.append(await reading.addresses.payments())

    sending.before |= {"sign": ask_the_other_copy, "broadcast": ask_the_other_copy}

    async with stage.copy(ETH=reading) as copy, stage.copy(ETH=sending) as other_copy:
        swap = await swap_at(stage, copy, REFUND_QUEUED)
        await other_copy.pay_out("ETH")

    [tx_hash] = await stage.tx_hashes()
    assert told == [{}, {swap["deposit_address"]: {tx_hash}}]


@pytest.mark.parametrize("kind", TxKind)
async def test_only_a_dead_refund_is_not_told_any_more(stage: Stage, kind: TxKind) -> None:
    network = ListeningNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        swap = await swap_at(stage, copy, [*REFUND_QUEUED, "ETH payments"])
        [tx_hash] = await stage.tx_hashes()
        stage.networks["ETH"].forced_states[str(tx_hash)] = TxState(kind)
        await copy.pay_out("ETH")

        assert await stage.column("SELECT state FROM payment_txs") == [kind]
        assert await network.addresses.payments() == ({} if kind is TxKind.DEAD else {swap["deposit_address"]: {tx_hash}})


async def test_a_payout_and_refunds_from_other_addresses_are_not_told(stage: Stage) -> None:
    network = ListeningNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        await swap_at(stage, copy, PAYOUT_SENT)
        before_the_refund = network.addresses
        refunded = await swap_at(stage, copy, [*REFUND_QUEUED, "ETH payments"])

        assert len(await stage.tx_hashes()) == 2
        assert await before_the_refund.payments() == {}
        assert set(await network.addresses.payments()) == {refunded["deposit_address"]}
