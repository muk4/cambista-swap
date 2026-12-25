import os
from typing import TYPE_CHECKING, override

from interfering_network import InterferingNetwork

from cambista.chains.base import TxKind

if TYPE_CHECKING:
    from cambista.chains.base import ChainAdapter, Cursor, Deposit, Reading, SignedTx, Transfer, TxState, WatchedAddresses

FOUND_A_DEPOSIT = "after a deposit is found"
CONFIRMED_A_DEPOSIT = "after a deposit is confirmed"
SIGNED = "after a transaction is signed"
BEFORE_FIRST_SEND = "before a saved transaction is first sent"
AFTER_FIRST_SEND = "after a transaction is first sent"
CONFIRMED_A_PAYMENT = "after a payment is confirmed"
MONEY_DEATHS = (SIGNED, BEFORE_FIRST_SEND, AFTER_FIRST_SEND)
DEATHS = (FOUND_A_DEPOSIT, CONFIRMED_A_DEPOSIT, *MONEY_DEATHS, CONFIRMED_A_PAYMENT)
EXIT_CODE_OF_THE_FIRST_DEATH = 40


def exit_code(death: str) -> int:
    return EXIT_CODE_OF_THE_FIRST_DEATH + DEATHS.index(death)


class Death:
    def __init__(self, moment: str, skipped: int) -> None:
        self._moment = moment
        self._left = skipped

    def reached(self, moment: str) -> None:
        if moment != self._moment:
            return

        if self._left == 0:
            os._exit(exit_code(moment))

        self._left -= 1


class DyingNetwork(InterferingNetwork):
    def __init__(self, network: ChainAdapter, death: Death) -> None:
        super().__init__(network)
        self._death = death
        self._unsent: set[str] = set()

    @override
    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        reading = await super().find_deposits(addresses, cursor)

        if reading.deposits:
            self._death.reached(FOUND_A_DEPOSIT)

        return reading

    @override
    async def deposit_state(self, deposit: Deposit) -> TxState:
        state = await super().deposit_state(deposit)

        if state.kind is TxKind.CONFIRMED:
            self._death.reached(CONFIRMED_A_DEPOSIT)

        return state

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        tx = await super().sign(transfer)
        self._unsent.add(tx.tx_hash)
        self._death.reached(SIGNED)

        return tx

    @override
    async def broadcast(self, tx: SignedTx) -> None:
        is_first = tx.tx_hash in self._unsent

        if is_first:
            self._death.reached(BEFORE_FIRST_SEND)

        await super().broadcast(tx)

        if is_first:
            self._unsent.discard(tx.tx_hash)
            self._death.reached(AFTER_FIRST_SEND)

    @override
    async def tx_state(self, tx: SignedTx) -> TxState:
        state = await super().tx_state(tx)

        if state.kind is TxKind.CONFIRMED:
            self._death.reached(CONFIRMED_A_PAYMENT)

        return state
