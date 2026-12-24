from typing import TYPE_CHECKING

from paid_from import unpaid

from cambista.chains.base import Deposit, Transfer

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cambista.chains.base import ChainAdapter, SignedTx


def every_call(address: str, tx: SignedTx) -> dict[str, Callable[[ChainAdapter], Awaitable[object]]]:
    return {
        "check_testnet": lambda network: network.check_testnet(),
        "balance": lambda network: network.balance(address),
        "find_deposits": lambda network: network.find_deposits(unpaid(address), None),
        "deposit_state": lambda network: network.deposit_state(Deposit(address, tx.tx_hash, tx.amount)),
        "sign": lambda network: network.sign(Transfer(None, address, tx.amount)),
        "broadcast": lambda network: network.broadcast(tx),
        "tx_state": lambda network: network.tx_state(tx),
    }
