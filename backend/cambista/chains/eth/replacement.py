from dataclasses import dataclass
from typing import TYPE_CHECKING

from eth_account import Account
from eth_account.typed_transactions.typed_transaction import TypedTransaction
from hexbytes import HexBytes

from cambista.chains.base import RejectedError
from cambista.chains.eth.provider import ProviderRefusalError
from cambista.chains.eth.signer import EthereumSigner, Fee, Payment
from cambista.chains.eth.wei import from_wei

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal
    from typing import Any

    from cambista.chains.base import SignedTx
    from cambista.chains.eth.keys import EthereumKeys
    from cambista.chains.eth.provider import EthereumProvider
    from cambista.config import EthereumConfig

HASH_BYTES = 32


@dataclass(frozen=True)
class Replacement:
    tx: SignedTx
    sender: str
    to_address: str
    nonce: int
    old_fee: Decimal
    new_fee: Decimal


def _number(value: str | int) -> int:
    return int(value, 16) if isinstance(value, str) else value


def _payment(content: Mapping[str, Any]) -> Payment:
    fee = Fee(_number(content["gas"]), _number(content["maxFeePerGas"]))

    return Payment(_number(content["nonce"]), HexBytes(content["to"]).to_0x_hex(), _number(content["value"]), fee)


class EthereumReplacement:
    def __init__(self, provider: EthereumProvider, keys: EthereumKeys, config: EthereumConfig) -> None:
        self._provider = provider
        self._keys = keys
        self._config = config
        self._signer = EthereumSigner(provider, config)

    async def send(self, transaction: str, index: int) -> Replacement:
        await self._provider.check_chain(self._config.chain_id)
        sender, content = await self._find(transaction)
        account = self._keys.account(index)

        if sender.lower() != account.address.lower():
            message = f"the transaction was sent from {sender}, but this seed gives {account.address}"
            raise RejectedError(message)

        stuck = _payment(content)

        if await self._provider.number("eth_getTransactionCount", account.address, "latest") > stuck.nonce:
            message = f"nonce {stuck.nonce} is already used in a block, so there is nothing to replace"
            raise RejectedError(message)

        payment = Payment(stuck.nonce, stuck.to_address, stuck.value, await self._higher_fee(stuck.fee))
        missing = payment.value + payment.fee.wei - await self._provider.number("eth_getBalance", account.address, "latest")

        if missing > 0:
            message = f"{account.address} needs {from_wei(missing)} ETH more to pay the higher fee"
            raise RejectedError(message)

        tx = self._signer.sign(account, payment)

        try:
            await self._provider.ask("eth_sendRawTransaction", f"0x{tx.raw_tx.hex()}")
        except ProviderRefusalError as error:
            raise RejectedError(str(error)) from None

        return Replacement(tx, account.address, payment.to_address, payment.nonce, from_wei(stuck.fee.wei), from_wei(payment.fee.wei))

    async def _find(self, transaction: str) -> tuple[str, Mapping[str, Any]]:
        try:
            given = HexBytes(transaction.removeprefix("\\x"))

            if len(given) > HASH_BYTES:
                return Account.recover_transaction(given), TypedTransaction.from_bytes(given).as_dict()
        except Exception:  # noqa: BLE001 - whatever breaks the decoding, this is not a transaction
            message = "this is neither the hash nor the raw content of a transaction"
            raise RejectedError(message) from None

        found = await self._provider.record("eth_getTransactionByHash", given.to_0x_hex())

        if found is None:
            message = "the provider does not know this hash any more, so give the raw transaction from payment_txs.raw_tx instead"
            raise RejectedError(message)

        return found["from"], found

    async def _higher_fee(self, old: Fee) -> Fee:
        lowest_accepted = int(old.gas_price * self._config.replacement_multiplier) + 1

        return Fee(old.gas, max(lowest_accepted, await self._signer.raised_gas_price()))
