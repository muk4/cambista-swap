from decimal import Decimal

import pytest

from cambista.chains.base import AmountBelowFeeError, RejectedError, Transfer
from cambista.chains.memory import MemoryNetwork

pytestmark = pytest.mark.anyio

FEE = Decimal("0.0001")


@pytest.fixture
def network() -> MemoryNetwork:
    return MemoryNetwork("ETH", lambda _address: True, 6, FEE)


async def refund(network: MemoryNetwork, amount: str) -> dict[str, Decimal]:
    await network.broadcast(await network.sign(Transfer(1, "user", Decimal(amount))))

    return network.received("user")


async def test_a_transfer_from_a_deposit_address_pays_the_fee_from_its_amount(network: MemoryNetwork) -> None:
    network.pay(network.deposit_address(1), Decimal("0.5"))

    assert list((await refund(network, "0.5")).values()) == [Decimal("0.4999")]
    assert network.held(network.deposit_address(1)) == 0


async def test_a_transfer_from_the_payout_wallet_delivers_the_whole_amount(network: MemoryNetwork) -> None:
    tx = await network.sign(Transfer(None, "user", Decimal("0.5")))

    assert tx.amount == Decimal("0.5")


async def test_a_deposit_address_cannot_send_more_than_it_holds(network: MemoryNetwork) -> None:
    network.pay(network.deposit_address(1), Decimal("0.5"))
    network.pay(network.deposit_address(2), Decimal(9))

    with pytest.raises(RejectedError):
        await refund(network, "0.500000000000000001")

    await refund(network, "0.5")

    with pytest.raises(RejectedError):
        await refund(network, "0.5")


@pytest.mark.parametrize("amount", ["0.0001", "0.000099999999999999"])
async def test_an_amount_the_fee_eats_whole_is_not_signed(network: MemoryNetwork, amount: str) -> None:
    network.pay(network.deposit_address(1), Decimal(amount))

    with pytest.raises(AmountBelowFeeError):
        await refund(network, amount)


async def test_the_smallest_amount_above_the_fee_is_signed(network: MemoryNetwork) -> None:
    network.pay(network.deposit_address(1), Decimal("0.000100000000000001"))

    assert list((await refund(network, "0.000100000000000001")).values()) == [Decimal("0.000000000000000001")]
