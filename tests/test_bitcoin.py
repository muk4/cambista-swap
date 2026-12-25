from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from bdkpython import Transaction
from local_bitcoin import WALLET_FUNDS, bitcoin_of
from paid_from import unpaid

from cambista.chains.base import (
    AmountBelowFeeError,
    Deposit,
    ProviderUnavailableError,
    RejectedError,
    SignedTx,
    Transfer,
    TryLaterError,
    TxKind,
    TxState,
    WrongNetworkError,
)
from cambista.chains.btc.satoshi import from_satoshi, to_satoshi
from cambista.config import BITCOIN

if TYPE_CHECKING:
    from controlled_network import ControlledNetwork
    from local_bitcoin import LocalBitcoin

pytestmark = [pytest.mark.anyio, pytest.mark.local_only]

AMOUNT = Decimal("0.001")
SOMEBODY = "mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn"
SOMEBODY_ELSE = "2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc"
LOW_FEE = Decimal("0.000005")
HIGH_FEE = Decimal("0.00005")
CONFIRMED = TxState(TxKind.CONFIRMED, 1)
PENDING = TxState(TxKind.PENDING)
UNKNOWN = TxState(TxKind.UNKNOWN)
REPLACEABLE = 0xFFFFFFFD


@pytest.fixture
def network(networks: dict[str, ControlledNetwork]) -> LocalBitcoin:
    return bitcoin_of(networks)


def paid(network: LocalBitcoin, address: str, amount: Decimal = AMOUNT) -> str:
    tx_hash = network.pay(address, amount)
    network.mine()

    return tx_hash


async def found(network: LocalBitcoin, *addresses: str) -> list[Deposit]:
    return (await network.find_deposits(unpaid(*addresses), None)).deposits


async def sent(network: LocalBitcoin, order: Transfer) -> SignedTx:
    tx = await network.sign(order)
    await network.broadcast(tx)
    assert await network.tx_state(tx) == PENDING

    return tx


async def test_a_deposit_is_found_before_its_block_and_confirmed_by_one(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    deposit = Deposit(address, network.pay(address, AMOUNT), AMOUNT)

    assert await found(network, address, network.deposit_address(2)) == [deposit]
    assert await network.deposit_state(deposit) == PENDING

    network.mine()

    assert await found(network, address) == [deposit]
    assert await network.deposit_state(deposit) == CONFIRMED


async def test_one_transaction_pays_two_swaps_and_twice_the_same_one(network: LocalBitcoin) -> None:
    first, second = network.deposit_address(1), network.deposit_address(2)
    tx_hash = network.node.pay_outputs([(first, AMOUNT), (second, 3 * AMOUNT), (first, 2 * AMOUNT)], [network.node.free_coin()], LOW_FEE)
    network.mine()

    assert sorted(await found(network, first, second), key=lambda deposit: deposit.address != first) == [
        Deposit(first, tx_hash, 3 * AMOUNT),
        Deposit(second, tx_hash, 3 * AMOUNT),
    ]

    refund = await sent(network, Transfer(1, SOMEBODY, 3 * AMOUNT, deposit=tx_hash))
    network.mine()

    assert network.held(first) == 0
    assert network.held(second) == 3 * AMOUNT
    assert network.received(SOMEBODY)[refund.tx_hash] == refund.amount


@pytest.mark.parametrize("new_amount", [AMOUNT, 2 * AMOUNT, None], ids=["a higher fee", "another amount", "sent elsewhere"])
async def test_a_replaced_deposit_is_gone_and_what_replaced_it_is_another_one(network: LocalBitcoin, new_amount: Decimal | None) -> None:
    address, coin = network.deposit_address(1), network.node.free_coin()
    old = Deposit(address, network.node.pay_outputs([(address, AMOUNT)], [coin], LOW_FEE), AMOUNT)
    assert await found(network, address) == [old]

    outputs = [(SOMEBODY, AMOUNT)] if new_amount is None else [(address, new_amount)]
    tx_hash = network.node.pay_outputs(outputs, [coin], HIGH_FEE)
    replaced_by = [] if new_amount is None else [Deposit(address, tx_hash, new_amount)]

    assert await found(network, address) == replaced_by
    assert await network.deposit_state(old) == UNKNOWN

    network.mine()

    assert await found(network, address) == replaced_by
    assert await network.deposit_state(old) == UNKNOWN


async def test_a_deposit_leaves_with_its_block_and_comes_back_with_another(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    deposit = Deposit(address, paid(network, address), AMOUNT)
    assert await network.deposit_state(deposit) == CONFIRMED

    network.reorganise(deposit.tx_hash)
    assert (await found(network, address), await network.deposit_state(deposit)) == ([deposit], PENDING)

    network.forget(deposit.tx_hash)
    assert (await found(network, address), await network.deposit_state(deposit)) == ([], UNKNOWN)

    network.bring_back(deposit.tx_hash)
    network.mine()
    assert (await found(network, address), await network.deposit_state(deposit)) == ([deposit], CONFIRMED)


async def test_every_refund_spends_its_own_deposit_and_no_other_one(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    first, second, third = (paid(network, address, count * AMOUNT) for count in (1, 2, 1))
    refund = await sent(network, Transfer(1, SOMEBODY, AMOUNT, deposit=third))

    assert refund.chain_data["spends"].startswith(third)
    assert network.unspent(address) == {first, second}

    network.mine()
    await sent(network, Transfer(1, SOMEBODY_ELSE, 2 * AMOUNT, refund.chain_data, second))

    assert network.unspent(address) == {first}


async def test_a_collection_takes_the_main_deposit_first_and_all_when_asked(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    first, main = (paid(network, address) for _ in range(2))

    only_main = await network.sign(Transfer(1, network.payout_address(), AMOUNT, deposit=main))
    everything = await network.sign(Transfer(1, network.payout_address(), 2 * AMOUNT, deposit=main))

    assert only_main.chain_data["spends"].startswith(main)
    assert {coin.partition(":")[0] for coin in everything.chain_data["spends"].split()} == {first, main}

    with pytest.raises(RejectedError, match="do not add up"):
        await network.sign(Transfer(1, network.payout_address(), 3 * AMOUNT, deposit=main))


async def test_a_refund_waits_for_a_deposit_that_lost_its_block_and_is_refused_without_it(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    other, deposit = paid(network, address), paid(network, address)
    network.reorganise(deposit)

    with pytest.raises(TryLaterError, match="waits for a block again"):
        await network.sign(Transfer(1, SOMEBODY, AMOUNT, deposit=deposit))

    network.forget(deposit)
    network.mine()
    assert other in network.received(address)

    with pytest.raises(RejectedError, match="does not know"):
        await network.sign(Transfer(1, SOMEBODY, AMOUNT, deposit=deposit))


async def test_a_deposit_that_was_spent_is_not_spent_again(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    deposit = paid(network, address)
    paid(network, address)
    await sent(network, Transfer(1, SOMEBODY, AMOUNT, deposit=deposit))

    with pytest.raises(RejectedError, match="already spent by"):
        await network.sign(Transfer(1, SOMEBODY, AMOUNT, deposit=deposit))


async def test_a_payout_gives_the_change_back_and_can_be_replaced(network: LocalBitcoin) -> None:
    wallet = network.payout_address()
    before = network.held(wallet)
    tx = await sent(network, Transfer(None, SOMEBODY, AMOUNT))
    network.mine()

    assert await network.tx_state(tx) == CONFIRMED
    assert {source.sequence for source in Transaction(tx.raw_tx).input()} == {REPLACEABLE}
    assert network.received(SOMEBODY)[tx.tx_hash] == tx.amount == AMOUNT
    usual_fee = await network.transfer_fee(Transfer(None, SOMEBODY, AMOUNT))
    assert usual_fee <= before - network.held(wallet) - AMOUNT < Decimal("1.05") * usual_fee


@pytest.mark.parametrize(("market", "expected"), [(0.1, 2), (1, Decimal("2.5")), (10, 25), (1000, 50)])
async def test_the_fee_is_a_few_times_the_market_between_a_floor_and_a_ceiling(network: LocalBitcoin, market: float, expected: Decimal) -> None:
    network.stand_in.fastest_fee = market
    before = network.held(network.payout_address())
    tx = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    change = Transaction(tx.raw_tx).output()[1].value.to_sat()
    fee = to_satoshi(before - AMOUNT) - change

    assert fee / Transaction(tx.raw_tx).vsize() == pytest.approx(float(expected), rel=0.01)


async def test_a_payout_never_spends_change_that_still_waits_for_a_block(network: LocalBitcoin) -> None:
    first = await sent(network, Transfer(None, SOMEBODY, AMOUNT))

    with pytest.raises(TryLaterError, match="wait for a block"):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT, first.chain_data))

    network.mine()
    second = await sent(network, Transfer(None, SOMEBODY, AMOUNT, first.chain_data))
    network.reorganise(first.tx_hash)

    with pytest.raises(TryLaterError, match="wait for a block"):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT, second.chain_data))


async def test_nothing_is_signed_while_the_provider_does_not_know_the_last_payment(network: LocalBitcoin) -> None:
    network.fall_behind()
    first = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    await network.broadcast(first)

    with pytest.raises(TryLaterError, match="provider is behind"):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT, first.chain_data))

    network.catch_up()
    network.mine()
    await sent(network, Transfer(None, SOMEBODY, AMOUNT, first.chain_data))


async def confirmed_payouts(network: LocalBitcoin, count: int) -> list[SignedTx]:
    payouts: list[SignedTx] = []

    for _ in range(count):
        payouts.insert(0, await sent(network, Transfer(None, SOMEBODY, AMOUNT, payouts[0].chain_data if payouts else None)))
        network.mine()

    return payouts


def next_payout(payouts: list[SignedTx], amount: Decimal = AMOUNT) -> Transfer:
    return Transfer(None, SOMEBODY_ELSE, amount, payouts[0].chain_data, recent=tuple(payout.chain_data for payout in payouts))


async def test_nothing_is_signed_on_a_view_from_before_several_payouts(network: LocalBitcoin) -> None:
    before = network.stand_in.now()
    payouts = await confirmed_payouts(network, 3)
    network.stand_in.frozen = before

    with pytest.raises(TryLaterError, match="provider is behind"):
        await network.sign(next_payout(payouts))

    network.catch_up()
    await sent(network, next_payout(payouts))


async def test_a_payout_that_lost_its_block_keeps_its_coins_and_can_be_sent_again(network: LocalBitcoin) -> None:
    [lost] = await confirmed_payouts(network, 1)
    paid(network, network.payout_address(), WALLET_FUNDS / 2)
    network.forget(lost.tx_hash)
    paid(network, network.payout_address(), WALLET_FUNDS / 4)

    after = await sent(network, next_payout([lost]))
    network.mine()
    assert not {*lost.chain_data["spends"].split()} & {*after.chain_data["spends"].split()}

    with pytest.raises(TryLaterError, match="provider is behind"):
        await network.sign(next_payout([after, lost], WALLET_FUNDS))

    network.bring_back(lost.tx_hash)
    await network.broadcast(lost)
    network.mine()
    assert network.received(SOMEBODY)[lost.tx_hash] == AMOUNT


async def test_two_payments_signed_on_the_same_state_cannot_both_go_through(network: LocalBitcoin) -> None:
    first = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    second = await network.sign(Transfer(None, SOMEBODY, 2 * AMOUNT))
    await network.broadcast(first)

    with pytest.raises(RejectedError):
        await network.broadcast(second)

    assert await network.tx_state(second) == UNKNOWN

    network.mine()

    assert await network.tx_state(first) == CONFIRMED
    assert await network.tx_state(second) == TxState(TxKind.DEAD)
    await network.broadcast(second)
    assert list(network.received(SOMEBODY).values()).count(2 * AMOUNT) == 0


async def test_a_payment_is_dead_only_while_a_confirmed_transaction_holds_its_coins(network: LocalBitcoin) -> None:
    first = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    second = await sent(network, Transfer(None, SOMEBODY, 2 * AMOUNT))
    network.mine()
    assert (await network.tx_state(first)).kind is TxKind.DEAD

    network.reorganise(second.tx_hash)
    assert await network.tx_state(first) == UNKNOWN


async def test_too_little_for_the_network_is_never_signed(network: LocalBitcoin) -> None:
    address, dust = network.deposit_address(1), Decimal("0.000003")
    deposit = paid(network, address, dust)

    with pytest.raises(AmountBelowFeeError):
        await network.sign(Transfer(1, SOMEBODY, dust, deposit=deposit))

    with pytest.raises(RejectedError, match="too little for the network to take"):
        await network.sign(Transfer(None, SOMEBODY, from_satoshi(100)))

    with pytest.raises(RejectedError, match="too little for"):
        await network.sign(Transfer(None, SOMEBODY, network.funds))


async def test_a_flood_of_small_coins_does_not_stop_the_payouts(network: LocalBitcoin) -> None:
    wallet = network.payout_address()
    first = await sent(network, Transfer(None, SOMEBODY, AMOUNT))
    network.mine()
    network.node.pay_outputs([(wallet, Decimal("0.00000600"))] * 200, [network.node.free_coin()], HIGH_FEE)
    network.mine()

    second = await sent(network, Transfer(None, SOMEBODY, AMOUNT, first.chain_data))
    network.mine()
    assert len(second.chain_data["spends"].split()) == 1

    network.stand_in.most_unspent = 100
    third = await sent(network, Transfer(None, SOMEBODY, AMOUNT, second.chain_data))
    network.mine()
    assert third.chain_data["spends"] == f"{second.tx_hash}:1"

    with pytest.raises(ProviderUnavailableError, match="Too many"):
        await network.sign(Transfer(None, SOMEBODY, AMOUNT))


async def flood(network: LocalBitcoin) -> None:
    network.node.pay_outputs([(network.payout_address(), Decimal("0.00000600"))] * 200, [network.node.free_coin()], HIGH_FEE)
    network.mine()
    network.stand_in.most_unspent = 100


async def test_a_flooded_wallet_pays_with_the_change_of_earlier_payouts_too(network: LocalBitcoin) -> None:
    [older] = await confirmed_payouts(network, 1)
    paid(network, network.payout_address(), 2 * WALLET_FUNDS)
    newer = await sent(network, Transfer(None, SOMEBODY, 2 * WALLET_FUNDS - AMOUNT, older.chain_data))
    network.mine()
    await flood(network)

    payout = await sent(network, next_payout([newer, older], WALLET_FUNDS / 2))
    assert payout.chain_data["spends"].split()[0] == f"{older.tx_hash}:1"


async def test_a_flooded_wallet_with_too_little_known_change_waits_and_refuses_nothing(network: LocalBitcoin) -> None:
    payouts = await confirmed_payouts(network, 1)
    await flood(network)

    with pytest.raises(ProviderUnavailableError, match="Too many"):
        await network.sign(next_payout(payouts, 2 * WALLET_FUNDS))

    network.forget(payouts[0].tx_hash)

    with pytest.raises(ProviderUnavailableError, match="Too many"):
        await network.sign(next_payout(payouts))


async def test_a_provider_of_another_network_is_found_out(network: LocalBitcoin) -> None:
    await network.check_testnet()
    network.stand_in.genesis_hash = BITCOIN.genesis_hash
    network.mine()

    with pytest.raises(WrongNetworkError, match=BITCOIN.genesis_hash):
        await network.check_testnet()

    with pytest.raises(WrongNetworkError):
        await found(network, network.deposit_address(1))


async def test_a_provider_that_went_back_or_stopped_is_not_current(network: LocalBitcoin) -> None:
    address = network.deposit_address(1)
    network.fall_behind()
    reading = await network.find_deposits(unpaid(address), None)
    assert (reading.is_complete, reading.is_current) == (True, True)

    network.catch_up()
    network.mine()
    await found(network, address)
    network.node.drop_blocks_from(network.node.height())
    reading = await network.find_deposits(unpaid(address), None)
    assert (reading.is_complete, reading.is_current) == (False, False)

    network.mine()
    network.stand_in.tip_age_seconds = network.settings.newest_block_seconds + 60
    network.mine()
    reading = await network.find_deposits(unpaid(address), None)
    assert (reading.is_complete, reading.is_current) == (False, False)


async def test_a_lost_answer_to_a_sent_payment_leaves_it_to_be_asked_about(network: LocalBitcoin) -> None:
    tx = await network.sign(Transfer(None, SOMEBODY, AMOUNT))
    changed = replace(tx, raw_tx=tx.raw_tx[:-1])

    with pytest.raises(RejectedError):
        await network.broadcast(changed)

    assert await network.tx_state(tx) == UNKNOWN
    await network.broadcast(tx)
    assert await network.tx_state(tx) == PENDING
