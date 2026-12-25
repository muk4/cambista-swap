from dataclasses import dataclass
from typing import TYPE_CHECKING

from eth_account import Account
from eth_account.typed_transactions.typed_transaction import TypedTransaction
from eth_utils.crypto import keccak
from hexbytes import HexBytes

from cambista.chains.base import RejectedError
from cambista.chains.eth.provider import ProviderRefusalError
from cambista.chains.eth.refusals import ALREADY_KNOWN, says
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
SIGNED_FIELDS = (
    "type",
    "chainId",
    "nonce",
    "value",
    "gas",
    "maxFeePerGas",
    "maxPriorityFeePerGas",
    "accessList",
    "v",
    "r",
    "s",
)


@dataclass(frozen=True)
class Replacement:
    tx: SignedTx
    old_hash: str
    sender: str
    to_address: str
    nonce: int
    old_fee: Decimal
    new_fee: Decimal

    @property
    def tied_by(self) -> str:
        return f"with nonce {self.nonce}"


@dataclass(frozen=True)
class _Stuck:
    tx_hash: str
    sender: str
    payment: Payment


def _read(raw_tx: HexBytes, chain_id: int) -> _Stuck:
    try:
        sender = Account.recover_transaction(raw_tx)
        content = TypedTransaction.from_bytes(raw_tx).as_dict()
        payment = Payment(content["nonce"], content["to"].to_0x_hex(), content["value"], Fee(content["gas"], content["maxFeePerGas"]))
    except Exception:  # noqa: BLE001 - whatever breaks the decoding, this is not a transaction of the service
        message = "this is neither the hash nor the raw content of a transaction of this service"
        raise RejectedError(message) from None

    if content["chainId"] != chain_id or content["data"] or content["accessList"]:
        message = "this is not a plain transfer on the network of this service"
        raise RejectedError(message)

    return _Stuck(HexBytes(keccak(raw_tx)).to_0x_hex(), sender, payment)


def _rebuild(found: Mapping[str, Any], tx_hash: HexBytes) -> HexBytes:
    try:
        signed = {field: found[field] for field in SIGNED_FIELDS} | {"to": HexBytes(found["to"]), "data": found["input"]}
        raw_tx = HexBytes(TypedTransaction.from_dict(signed).encode())
    except Exception:  # noqa: BLE001 - whatever breaks the encoding, this is not a transaction of the service
        raw_tx = HexBytes(b"")

    if keccak(raw_tx) != tx_hash:
        message = "the provider answered with a transaction that does not have this hash"
        raise RejectedError(message)

    return raw_tx


class EthereumReplacement:
    def __init__(self, provider: EthereumProvider, keys: EthereumKeys, index: int, payout_address: str, config: EthereumConfig) -> None:
        self._provider = provider
        self._account = keys.account(index)
        self._payout_address = payout_address
        self._config = config
        self._signer = EthereumSigner(provider, config)

    async def prepare(self, transaction: str) -> Replacement:
        await self._provider.check_chain(self._config.chain_id)
        stuck = _read(await self._raw_tx(transaction), self._config.chain_id)
        old, sender = stuck.payment, self._account.address

        if stuck.sender != sender:
            message = f"the transaction was sent from {stuck.sender}, but this seed gives {sender}"
            raise RejectedError(message)

        if await self._provider.number("eth_getTransactionCount", sender, "latest") > old.nonce:
            message = f"a transaction with nonce {old.nonce} is already in a block, look for it at {sender} in the explorer"
            raise RejectedError(message)

        fee = await self._higher_fee(old.fee)
        payment = Payment(old.nonce, old.to_address, self._replacement_value(old, fee), fee)
        missing = payment.value + payment.fee.wei - await self._provider.number("eth_getBalance", sender, "latest")

        if missing > 0:
            message = f"{sender} needs {from_wei(missing)} ETH more to pay the higher fee"
            raise RejectedError(message)

        tx = self._signer.sign(self._account, payment)

        return Replacement(tx, stuck.tx_hash, sender, payment.to_address, payment.nonce, from_wei(old.fee.wei), from_wei(payment.fee.wei))

    async def send(self, replacement: Replacement) -> None:
        try:
            await self._provider.send(replacement.tx.raw_tx)
        except ProviderRefusalError as error:
            if not says(error.reason, ALREADY_KNOWN):
                raise RejectedError(str(error)) from None

    async def _raw_tx(self, transaction: str) -> HexBytes:
        try:
            given = HexBytes(transaction.removeprefix("\\x"))
        except ValueError:
            message = "this is neither the hash nor the raw content of a transaction"
            raise RejectedError(message) from None

        if len(given) != HASH_BYTES:
            return given

        found = await self._provider.record("eth_getTransactionByHash", given.to_0x_hex())

        if found is None:
            message = "the provider does not know this hash any more, so give the raw transaction from payment_txs.raw_tx instead"
            raise RejectedError(message)

        return _rebuild(found, given)

    def _replacement_value(self, old: Payment, fee: Fee) -> int:
        is_from_the_payout_wallet = self._account.address == self._payout_address

        if is_from_the_payout_wallet or old.to_address != self._payout_address.lower():
            return old.value

        increase = fee.wei - old.fee.wei

        if old.value <= increase:
            message = (
                f"the fee goes up by {from_wei(increase).normalize():f} ETH, which takes all of the {from_wei(old.value).normalize():f} ETH "
                "this transfer to the payout wallet sends, so wait until the network fee is lower"
            )
            raise RejectedError(message)

        return old.value - increase

    async def _higher_fee(self, old: Fee) -> Fee:
        lowest_accepted = int(old.gas_price * self._config.replacement_multiplier) + 1

        return Fee(old.gas, max(lowest_accepted, await self._signer.raised_gas_price()))
