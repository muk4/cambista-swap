import asyncio
from typing import TYPE_CHECKING

from cambista.chains.base import AmountBelowFeeError, ProviderUnavailableError, RejectedError, TxKind, TxState
from cambista.chains.eth.blocks import EthereumBlocks
from cambista.chains.eth.deposit_reader import SUCCESS, DepositReader
from cambista.chains.eth.nonce import NonceHistory
from cambista.chains.eth.provider import ProviderRefusalError
from cambista.chains.eth.signer import EthereumSigner, Fee, Payment
from cambista.chains.eth.wei import from_wei, to_wei

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from decimal import Decimal

    from cambista.chains.base import Cursor, Deposit, SignedTx, Transfer
    from cambista.chains.eth.keys import EthereumKeys
    from cambista.chains.eth.provider import EthereumProvider
    from cambista.config import EthereumConfig

ALREADY_KNOWN = ("already known", "alreadyknown", "already imported")
NONCE_USED = ("nonce too low", "oldnonce")


class EthereumNetwork:
    def __init__(
        self,
        provider: EthereumProvider,
        payout_keys: EthereumKeys,
        deposit_keys: EthereumKeys,
        address_check: Callable[[str], bool],
        config: EthereumConfig,
    ) -> None:
        self._provider = provider
        self._payout_keys = payout_keys
        self._deposit_keys = deposit_keys
        self._address_check = address_check
        self._config = config
        self._blocks = EthereumBlocks(provider, config.confirmations)
        self._deposits = DepositReader(provider, self._blocks, config)
        self._nonces = NonceHistory(provider, self._blocks)
        self._signer = EthereumSigner(provider, config)

    async def check_testnet(self) -> None:
        await self._provider.in_time(self._provider.check_chain(self._config.chain_id))

    def is_valid_address(self, address: str) -> bool:
        return self._address_check(address)

    def deposit_address(self, index: int) -> str:
        return self._deposit_keys.address(index)

    def payout_address(self) -> str:
        return self._payout_keys.address(0)

    async def balance(self, address: str) -> Decimal:
        return from_wei(await self._provider.in_time(self._settled_balance(address)))

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> tuple[list[Deposit], Cursor]:
        reading = await self._deposits.read(addresses, cursor)

        return reading.deposits, reading.cursor

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return await self._provider.in_time(self._known_state(deposit.tx_hash))

    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._provider.in_time(self._sign(transfer))

    async def broadcast(self, tx: SignedTx) -> None:
        await self._provider.in_time(self._broadcast(tx))

    async def tx_state(self, tx: SignedTx) -> TxState:
        return await self._provider.in_time(self._sent_state(tx))

    async def close(self) -> None:
        await self._provider.close()

    async def _broadcast(self, tx: SignedTx) -> None:
        try:
            await self._provider.ask("eth_sendRawTransaction", f"0x{tx.raw_tx.hex()}")
        except ProviderRefusalError as error:
            if not await self._has_it_already(tx, error.reason.lower()):
                raise RejectedError(str(error)) from None

    async def _has_it_already(self, tx: SignedTx, refusal: str) -> bool:
        if any(said in refusal for said in NONCE_USED):
            return await self._provider.record("eth_getTransactionReceipt", tx.tx_hash) is not None

        return any(said in refusal for said in ALREADY_KNOWN)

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

        block = int(receipt["blockNumber"], 16)
        required = self._config.confirmations
        confirmations = max(1, await self._blocks.head() - block + 1)

        if confirmations < required:
            return TxState(TxKind.PENDING, confirmations)

        if not await self._blocks.are_built_on(block, receipt["blockHash"]):
            return TxState(TxKind.PENDING, required - 1)

        return TxState(TxKind.CONFIRMED if receipt["status"] == SUCCESS else TxKind.REVERTED, confirmations)

    async def _sign(self, transfer: Transfer) -> SignedTx:
        account = self._payout_keys.account(0) if transfer.from_index is None else self._deposit_keys.account(transfer.from_index)
        value = to_wei(transfer.amount)
        block = await self._blocks.head()
        nonce, waiting_nonce, balance, gas_price = await asyncio.gather(
            self._provider.number("eth_getTransactionCount", account.address, hex(block)),
            self._provider.number("eth_getTransactionCount", account.address, "pending"),
            self._provider.number("eth_getBalance", account.address, hex(block)),
            self._signer.raised_gas_price(),
        )

        if transfer.after is not None and nonce <= int(transfer.after["nonce"]):
            message = f"The provider is behind: it still gives nonce {nonce} of {account.address}, which was used"
            raise ProviderUnavailableError(message)

        if balance < value:
            message = f"{account.address} holds {from_wei(balance)} ETH, less than {transfer.amount}"
            raise RejectedError(message)

        fee = Fee(await self._signer.gas(account.address, transfer.to_address, value), gas_price)

        if transfer.from_index is not None:
            value -= fee.wei

        if value <= 0:
            message = f"The fee of {from_wei(fee.wei)} ETH takes all of {transfer.amount}"
            raise AmountBelowFeeError(message)

        if balance < value + fee.wei:
            message = f"{account.address} holds {from_wei(balance)} ETH, less than {transfer.amount} and the fee of {from_wei(fee.wei)}"
            raise RejectedError(message)

        return self._signer.sign(account, Payment(max(nonce, waiting_nonce), transfer.to_address, value, fee))
