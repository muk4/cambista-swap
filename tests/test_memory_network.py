from decimal import Decimal

import pytest

from cambista.chains.base import AmountBelowFeeError, RejectedError, Transfer, TxKind, TxState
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


async def balances(network: MemoryNetwork) -> list[str]:
    return [format(await network.balance(address), "f") for address in (network.payout_address(), network.deposit_address(1), "user")]


async def test_a_confirmed_refund_leaves_the_deposit_address_with_its_fee_and_never_the_payout_wallet(network: MemoryNetwork) -> None:
    network.funds = Decimal(2)
    network.pay(network.deposit_address(1), Decimal("0.5"))
    network.mine(6)
    await refund(network, "0.3")
    network.mine(5)
    assert await balances(network) == ["2", "0.5", "0"]

    network.mine()
    assert await balances(network) == ["2", "0.2000", "0.2999"]


async def test_a_confirmed_payout_costs_the_payout_wallet_its_amount_and_the_fee(network: MemoryNetwork) -> None:
    network.funds = Decimal(2)
    await network.broadcast(await network.sign(Transfer(None, "user", Decimal("0.5"))))
    network.mine(5)
    assert await balances(network) == ["2", "0", "0"]

    network.mine()
    assert await balances(network) == ["1.4999", "0", "0.5"]


async def test_a_transfer_that_was_executed_with_an_error_moves_nothing(network: MemoryNetwork) -> None:
    network.funds = Decimal(2)
    tx = await network.sign(Transfer(None, "user", Decimal("0.5")))
    await network.broadcast(tx)
    network.forced_states[tx.tx_hash] = TxState(TxKind.REVERTED, 6)
    network.mine(6)

    assert await balances(network) == ["2", "0", "0"]


async def test_a_read_that_stops_short_says_so_and_the_next_one_goes_on(network: MemoryNetwork) -> None:
    paid = [network.pay("user", Decimal(1)) for _ in range(3)]
    network.read_limit = 2
    first = await network.find_deposits(["user"], None)
    second = await network.find_deposits(["user"], first.cursor)

    assert ([deposit.tx_hash for deposit in first.deposits], first.is_complete) == (paid[:2], False)
    assert ([deposit.tx_hash for deposit in second.deposits], second.is_complete) == (paid[2:], True)
