from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from bdkpython import Address, Transaction

from cambista.chains.base import TEST_WALLET_INDEX, RejectedError, SignedTx
from cambista.chains.btc.answers import SPEND
from cambista.chains.btc.provider import RefusedRequestError
from cambista.chains.btc.refusal import ALREADY_THERE, says
from cambista.chains.btc.satoshi import from_satoshi
from cambista.chains.btc.saved_data import Outpoint, Spent
from cambista.chains.btc.signer import BitcoinSigner, Coin, DustError, NotEnoughError, Payment

if TYPE_CHECKING:
    from cambista.chains.btc.keys import BitcoinKeys
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig

HASH_BYTES = 32


@dataclass(frozen=True)
class Replacement:
    tx: SignedTx
    old_hash: str
    sender: str
    to_address: str
    old_fee: Decimal
    new_fee: Decimal

    @property
    def tied_by(self) -> str:
        return f"spending {self.tx.chain_data['spends']}"


@dataclass(frozen=True)
class _Stuck:
    tx_hash: str
    spends: tuple[Outpoint, ...]
    to_address: str
    paid: int
    sent: int
    vbytes: int


class BitcoinReplacement:
    def __init__(self, provider: BitcoinProvider, keys: BitcoinKeys, deposit_index: int | None, config: BitcoinConfig) -> None:
        index = deposit_index or 0
        self._provider = provider
        self._sender = keys.address(index)
        self._owner = keys.descriptor(index)
        self._network = keys.network
        self._sends_all = deposit_index not in {None, TEST_WALLET_INDEX}
        self._config = config
        self._signer = BitcoinSigner(provider, keys.network, config)

    async def prepare(self, transaction: str) -> Replacement:
        await self._provider.check_genesis()
        stuck = self._read(await self._raw_tx(transaction))
        coins = [await self._coin(place) for place in stuck.spends]
        old_fee = sum(coin.satoshi for coin in coins) - stuck.sent
        old_rate = Decimal(old_fee) / stuck.vbytes
        lowest_accepted = max(old_rate * self._config.replacement_multiplier, old_rate + self._config.replacement_step)
        payment = Payment(stuck.to_address, None if self._sends_all else stuck.paid)

        try:
            signed = self._signer.sign(self._owner, coins, payment, max(lowest_accepted, await self._signer.fee_rate()))
        except NotEnoughError, DustError:
            message = "the coins of this transaction are too small for the higher fee, so wait until it goes through or the network fee is lower"
            raise RejectedError(message) from None

        tx = SignedTx(signed.tx_hash, signed.raw_tx, Spent(signed.tx_hash, stuck.spends).chain_data, from_satoshi(signed.paid))

        return Replacement(tx, stuck.tx_hash, self._sender, stuck.to_address, from_satoshi(old_fee), from_satoshi(signed.fee))

    async def send(self, replacement: Replacement) -> None:
        try:
            await self._provider.send(replacement.tx.raw_tx)
        except RefusedRequestError as error:
            if not says(error.reason, ALREADY_THERE):
                raise RejectedError(str(error)) from None

    async def _raw_tx(self, transaction: str) -> bytes:
        try:
            given = bytes.fromhex(transaction.removeprefix("\\x").removeprefix("0x"))
        except ValueError:
            message = "this is neither the hash nor the raw content of a transaction"
            raise RejectedError(message) from None

        if len(given) != HASH_BYTES:
            return given

        if await self._provider.transaction(given.hex()) is None:
            message = "the provider does not know this hash any more, so give the raw transaction from payment_txs.raw_tx instead"
            raise RejectedError(message)

        raw_tx = bytes.fromhex(await self._provider.text(f"/tx/{given.hex()}/hex"))

        if str(Transaction(raw_tx).compute_txid()) != given.hex():
            message = "the provider answered with a transaction that does not have this hash"
            raise RejectedError(message)

        return raw_tx

    def _read(self, raw_tx: bytes) -> _Stuck:
        try:
            transaction = Transaction(raw_tx)
            outputs = transaction.output()
            to_address = str(Address.from_script(outputs[0].script_pubkey, self._network))
        except Exception:  # noqa: BLE001 - whatever breaks the decoding, this is not a transaction of the service
            message = "this is neither the hash nor the raw content of a transaction of this service"
            raise RejectedError(message) from None

        spends = tuple(Outpoint(str(source.previous_output.txid), source.previous_output.vout) for source in transaction.input())
        sent = sum(output.value.to_sat() for output in outputs)

        return _Stuck(str(transaction.compute_txid()), spends, to_address, outputs[0].value.to_sat(), sent, transaction.vsize())

    async def _coin(self, place: Outpoint) -> Coin:
        funding = await self._provider.transaction(place.tx_hash)

        if funding is None or funding.outputs[place.output].address != self._sender:
            message = f"the transaction spends {place.tx_hash}:{place.output}, which does not belong to {self._sender}"
            raise RejectedError(message)

        spend = await self._provider.ask(SPEND, f"/tx/{place.tx_hash}/outspend/{place.output}")

        if spend.status is not None and spend.status.is_confirmed:
            message = f"{spend.tx_hash}, which spends the same coins, is already in a block, look for it at {self._sender} in the explorer"
            raise RejectedError(message)

        return Coin(place, funding.outputs[place.output].value)
