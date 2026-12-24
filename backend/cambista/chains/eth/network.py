import asyncio
from typing import TYPE_CHECKING

from cambista.chains.base import AmountBelowFeeError, OwnAddresses, RejectedError, TryLaterError, TxKind, TxState
from cambista.chains.eth.blocks import EthereumBlocks
from cambista.chains.eth.deposit_reader import SUCCESS, DepositReader
from cambista.chains.eth.nonce import NonceHistory
from cambista.chains.eth.provider import ProviderRefusalError, quantity
from cambista.chains.eth.refusals import ALREADY_KNOWN, NONCE_USED, says
from cambista.chains.eth.saved_data import read_sender_and_nonce
from cambista.chains.eth.signer import EthereumSigner, Fee, Payment, Trial
from cambista.chains.eth.wei import from_wei, to_wei

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from decimal import Decimal

    from eth_account.signers.local import LocalAccount

    from cambista.chains.base import Cursor, Deposit, Reading, SignedTx, Transfer
    from cambista.chains.eth.keys import EthereumKeys
    from cambista.chains.eth.provider import EthereumProvider
    from cambista.config import EthereumConfig


class EthereumNetwork(OwnAddresses["EthereumKeys"]):
    def __init__(
        self,
        provider: EthereumProvider,
        payout_keys: EthereumKeys,
        deposit_keys: EthereumKeys,
        address_check: Callable[[str], bool],
        config: EthereumConfig,
    ) -> None:
        super().__init__(payout_keys, deposit_keys, address_check)
        self._provider = provider
        self._config = config
        self._blocks = EthereumBlocks(provider, config.confirmations)
        self._deposits = DepositReader(provider, self._blocks, config)
        self._nonces = NonceHistory(provider, self._blocks)
        self._signer = EthereumSigner(provider, config)
        self._last_confirmed_block = 0

    async def check_testnet(self) -> None:
        await self._provider.in_time(self._provider.check_chain(self._config.chain_id))

    async def balance(self, address: str) -> Decimal:
        return from_wei(await self._provider.in_time(self._settled_balance(address)))

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> Reading:
        return await self._deposits.read(addresses, cursor)

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return await self._provider.in_time(self._known_state(deposit.tx_hash))

    async def transfer_fee(self, transfer: Transfer) -> Decimal:
        return from_wei(await self._provider.in_time(self._fee_of(transfer)))

    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._provider.in_time(self._sign(transfer))

    async def broadcast(self, tx: SignedTx) -> None:
        try:
            await self._provider.in_time(self._provider.send(tx.raw_tx))
        except ProviderRefusalError as error:
            if not says(error.reason, (*ALREADY_KNOWN, *NONCE_USED)):
                raise RejectedError(str(error)) from None

    async def tx_state(self, tx: SignedTx) -> TxState:
        return await self._provider.in_time(self._sent_state(tx))

    async def close(self) -> None:
        await self._provider.close()

    async def _settled_balance(self, address: str) -> int:
        return await self._provider.number("eth_getBalance", address, hex(await self._blocks.last_settled()))

    async def _sent_state(self, tx: SignedTx) -> TxState:
        state = await self._known_state(tx.tx_hash)

        if state.kind is TxKind.UNKNOWN and await self._nonces.is_used_by_another(tx):
            return TxState(TxKind.DEAD)

        return state

    async def _known_state(self, tx_hash: str) -> TxState:
        receipt = await self._provider.record("eth_getTransactionReceipt", tx_hash)

        if receipt is None:
            known = await self._provider.record("eth_getTransactionByHash", tx_hash)

            return TxState(TxKind.UNKNOWN if known is None else TxKind.PENDING)

        block = quantity(receipt["blockNumber"])
        required = self._config.confirmations
        confirmations = max(1, await self._blocks.head() - block + 1)

        if confirmations < required:
            return TxState(TxKind.PENDING, confirmations)

        if not await self._blocks.are_built_on(block, receipt["blockHash"]):
            return TxState(TxKind.PENDING, required - 1)

        self._last_confirmed_block = max(self._last_confirmed_block, block)

        return TxState(TxKind.CONFIRMED if receipt["status"] == SUCCESS else TxKind.REVERTED, confirmations)

    def _account(self, from_index: int | None) -> LocalAccount:
        return self._payout_keys.account(0) if from_index is None else self._deposit_keys.account(from_index)

    async def _fee_of(self, transfer: Transfer) -> int:
        sender = self._account(transfer.from_index).address
        trial = Trial(sender, transfer.to_address, to_wei(transfer.amount), await self._blocks.head())
        gas, gas_price = await asyncio.gather(self._signer.gas(trial, self.payout_address()), self._signer.raised_gas_price())

        return Fee(gas, gas_price).wei

    async def _sign(self, transfer: Transfer) -> SignedTx:
        used_nonce = None if transfer.after is None else read_sender_and_nonce(transfer.after)[1]
        account = self._account(transfer.from_index)
        value = to_wei(transfer.amount)
        block = await self._blocks.head()

        if block < self._last_confirmed_block:
            message = f"The provider is behind: it is at block {block}, before block {self._last_confirmed_block}"
            raise TryLaterError(message)

        nonce, waiting_nonce, balance, gas_price = await asyncio.gather(
            self._provider.number("eth_getTransactionCount", account.address, hex(block)),
            self._provider.number("eth_getTransactionCount", account.address, "pending"),
            self._provider.number("eth_getBalance", account.address, hex(block)),
            self._signer.raised_gas_price(),
        )

        if used_nonce is not None and nonce <= used_nonce:
            message = f"The provider is behind: it still gives nonce {nonce} of {account.address}, which was used"
            raise TryLaterError(message)

        if balance < value:
            message = f"{account.address} holds {from_wei(balance)} ETH, less than {transfer.amount}"
            raise RejectedError(message)

        trial = Trial(account.address, transfer.to_address, value, block)
        fee = Fee(await self._signer.gas(trial, self.payout_address()), gas_price)

        if transfer.takes_fee_from_amount:
            value -= fee.wei

        if value <= 0:
            message = f"The fee of {from_wei(fee.wei)} ETH takes all of {transfer.amount}"
            raise AmountBelowFeeError(message)

        if balance < value + fee.wei:
            message = f"{account.address} holds {from_wei(balance)} ETH, less than {transfer.amount} and the fee of {from_wei(fee.wei)}"
            raise RejectedError(message)

        return self._signer.sign(account, Payment(max(nonce, waiting_nonce), transfer.to_address, value, fee))
