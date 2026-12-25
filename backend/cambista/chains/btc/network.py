from typing import TYPE_CHECKING

from cambista.chains.base import AmountBelowFeeError, OwnAddresses, RejectedError, SignedTx, TryLaterError, TxKind, TxState
from cambista.chains.btc.answers import ADDRESS_TOTALS, SPEND
from cambista.chains.btc.coins import Coins
from cambista.chains.btc.deposit_reader import DepositReader, state_of
from cambista.chains.btc.provider import RefusedRequestError
from cambista.chains.btc.refusal import is_refusal, may_have_gone_through
from cambista.chains.btc.remembered_states import RememberedStates
from cambista.chains.btc.satoshi import from_satoshi, to_satoshi
from cambista.chains.btc.saved_data import Spent
from cambista.chains.btc.sendings import Sendings
from cambista.chains.btc.signer import BitcoinSigner, DustError, NotEnoughError, Payment
from cambista.chains.btc.unused_address import unused_address

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from decimal import Decimal

    from bdkpython import Descriptor

    from cambista.chains.base import Cursor, Deposit, Reading, Transfer
    from cambista.chains.btc.coins import Purse
    from cambista.chains.btc.keys import BitcoinKeys
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.chains.btc.signer import Coin, Signed
    from cambista.config import BitcoinConfig


class BitcoinNetwork(OwnAddresses["BitcoinKeys"]):
    def __init__(
        self,
        provider: BitcoinProvider,
        config: BitcoinConfig,
        payout_keys: BitcoinKeys,
        deposit_keys: BitcoinKeys,
        address_check: Callable[[str], bool],
    ) -> None:
        super().__init__(payout_keys, deposit_keys, address_check)
        self._provider = provider
        self._config = config
        self._coins = Coins(provider, config)
        self._reader = DepositReader(provider, config, unused_address(payout_keys.network))
        self._signer = BitcoinSigner(provider, payout_keys.network, config)
        self._states = RememberedStates(provider.now, config)
        self._sendings = Sendings(provider.now, config)

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        return await self._reader.read(addresses, cursor)

    async def balance(self, address: str) -> Decimal:
        totals = await self._provider.in_time(self._provider.ask(ADDRESS_TOTALS, f"/address/{address}"))

        return from_satoshi(totals.confirmed.received - totals.confirmed.spent)

    async def check_testnet(self) -> None:
        await self._provider.in_time(self._provider.check_genesis())

    async def deposit_state(self, deposit: Deposit) -> TxState:
        async def ask() -> TxState:
            return await self._state_of(deposit.tx_hash)

        return self._reader.last_seen(deposit) or await self._provider.in_time(self._states.of(deposit.tx_hash, ask))

    async def transfer_fee(self, transfer: Transfer) -> Decimal:  # noqa: ARG002 - the fee depends on the size, not on the receiver or the amount
        fee_rate = await self._provider.in_time(self._signer.fee_rate())

        return from_satoshi(int(fee_rate * self._config.usual_vbytes))

    async def broadcast(self, tx: SignedTx) -> None:
        if not self._states.is_on_the_network(tx.tx_hash):
            await self._provider.in_time(self._sendings.send(tx.tx_hash, lambda: self._send(tx)))

    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._provider.in_time(self._sign(transfer))

    async def close(self) -> None:
        await self._reader.close()
        await self._provider.close()

    async def tx_state(self, tx: SignedTx) -> TxState:
        return await self._provider.in_time(self._states.of(tx.tx_hash, lambda: self._sent_state(tx)))

    async def _state_of(self, tx_hash: str) -> TxState:
        found = await self._provider.transaction(tx_hash)

        return TxState(TxKind.UNKNOWN) if found is None else state_of(found)

    async def _sent_state(self, tx: SignedTx) -> TxState:
        state = await self._state_of(tx.tx_hash)

        if state.kind is not TxKind.UNKNOWN:
            return state

        for coin in Spent.read(tx.chain_data).coins:
            spend = await self._provider.ask(SPEND, f"/tx/{coin.tx_hash}/outspend/{coin.output}")

            if spend.status is not None and spend.status.is_confirmed and spend.tx_hash not in {None, tx.tx_hash}:
                return TxState(TxKind.DEAD)

        return state

    async def _send(self, tx: SignedTx) -> str | None:
        try:
            await self._provider.send(tx.raw_tx)
        except RefusedRequestError as error:
            if may_have_gone_through(error.reason):
                return None

            if is_refusal(error.reason):
                return str(error)

            raise

        self._states.forget(tx.tx_hash)

        return None

    def _keys(self, from_index: int | None) -> tuple[str, Descriptor]:
        keys, index = (self._payout_keys, 0) if from_index is None else (self._deposit_keys, from_index)

        return keys.address(index), keys.descriptor(index)

    async def _sign(self, transfer: Transfer) -> SignedTx:
        address, owner = self._keys(transfer.from_index)

        if transfer.takes_fee_from_amount:
            coins = await self._coins.to_take(transfer, address)
            signed = self._sign_all(owner, coins, transfer, await self._signer.fee_rate())
        else:
            purse = await self._coins.to_pay_with(transfer, address)
            coins, signed = self._sign_with_enough(owner, purse, transfer, await self._signer.fee_rate())

        spent = Spent(signed.tx_hash, tuple(coin.place for coin in coins))

        return SignedTx(signed.tx_hash, signed.raw_tx, spent.chain_data, from_satoshi(signed.paid))

    def _sign_all(self, owner: Descriptor, coins: list[Coin], transfer: Transfer, fee_rate: Decimal) -> Signed:
        try:
            return self._signer.sign(owner, coins, Payment(transfer.to_address, None), fee_rate)
        except DustError, NotEnoughError:
            message = f"The fee at {fee_rate} satoshi for a virtual byte leaves too little of {transfer.amount} BTC to send"
            raise AmountBelowFeeError(message) from None

    def _sign_with_enough(self, owner: Descriptor, purse: Purse, transfer: Transfer, fee_rate: Decimal) -> tuple[list[Coin], Signed]:
        payment = Payment(transfer.to_address, to_satoshi(transfer.amount))
        coins = purse.coins
        held = 0

        for count, coin in enumerate(coins[: self._config.most_inputs], start=1):
            held += coin.satoshi

            if held <= to_satoshi(transfer.amount):
                continue

            try:
                return coins[:count], self._signer.sign(owner, coins[:count], payment, fee_rate)
            except NotEnoughError:
                continue
            except DustError:
                message = f"{transfer.amount} BTC is too little for the network to take"
                raise RejectedError(message) from None

        if purse.may_hold_more_than(to_satoshi(transfer.amount)):
            raise TryLaterError(purse.why_hidden)

        message = f"The confirmed coins of the wallet hold {from_satoshi(held)} BTC, too little for {transfer.amount} and the fee"
        raise RejectedError(message)
