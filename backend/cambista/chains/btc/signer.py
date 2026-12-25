from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import TYPE_CHECKING

from bdkpython import (
    Address,
    Amount,
    CreateTxError,
    FeeRate,
    Input,
    OutPoint,
    Persister,
    SignOptions,
    TxBuilder,
    Txid,
    TxOrdering,
    TxOut,
    Wallet,
)

from cambista.chains.btc.answers import FEES

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bdkpython import Descriptor, Network, Psbt

    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.chains.btc.saved_data import Outpoint
    from cambista.config import BitcoinConfig

REPLACEABLE = 0xFFFFFFFD
VBYTES_IN_1000_WEIGHT_UNITS = 250


class NotEnoughError(Exception):
    pass


class DustError(Exception):
    pass


@dataclass(frozen=True)
class Coin:
    place: Outpoint
    satoshi: int
    height: int = 0


@dataclass(frozen=True)
class Payment:
    to_address: str
    satoshi: int | None


@dataclass(frozen=True)
class Signed:
    tx_hash: str
    raw_tx: bytes
    paid: int
    fee: int
    vbytes: int


def _spending(output: TxOut) -> Input:
    return Input(
        non_witness_utxo=None,
        witness_utxo=output,
        partial_sigs={},
        sighash_type=None,
        redeem_script=None,
        witness_script=None,
        bip32_derivation={},
        final_script_sig=None,
        final_script_witness=None,
        ripemd160_preimages={},
        sha256_preimages={},
        hash160_preimages={},
        hash256_preimages={},
        tap_key_sig=None,
        tap_script_sigs={},
        tap_scripts={},
        tap_key_origins={},
        tap_internal_key=None,
        tap_merkle_root=None,
        proprietary={},
        unknown={},
    )


class BitcoinSigner:
    def __init__(self, provider: BitcoinProvider, network: Network, config: BitcoinConfig) -> None:
        self._provider = provider
        self._network = network
        self._config = config

    async def fee_rate(self) -> Decimal:
        market = (await self._provider.ask(FEES, "/v1/fees/recommended")).fastest
        raised = market * self._config.fee_multiplier

        return min(max(raised, self._config.lowest_fee_rate), self._config.highest_fee_rate)

    def sign(self, owner: Descriptor, coins: Sequence[Coin], payment: Payment, fee_rate: Decimal) -> Signed:
        wallet = Wallet.create_single(owner, self._network, Persister.new_in_memory(), 1)
        psbt = self._unsigned(wallet, owner, coins, payment, fee_rate)
        is_signed = wallet.sign(
            psbt,
            SignOptions(
                trust_witness_utxo=True,
                assume_height=None,
                allow_all_sighashes=False,
                try_finalize=True,
                sign_with_tap_internal_key=False,
                allow_grinding=True,
            ),
        )

        if not is_signed:
            message = "The coins do not belong to the key that has to sign for them"
            raise ValueError(message)

        transaction = psbt.extract_tx()

        return Signed(
            str(transaction.compute_txid()), transaction.serialize(), transaction.output()[0].value.to_sat(), psbt.fee(), transaction.vsize()
        )

    def _unsigned(self, wallet: Wallet, owner: Descriptor, coins: Sequence[Coin], payment: Payment, fee_rate: Decimal) -> Psbt:
        own_script = owner.derive_address(0, self._network).script_pubkey()
        receiver = Address(payment.to_address, self._network).script_pubkey()
        rate = FeeRate.from_sat_per_kwu(int((fee_rate * VBYTES_IN_1000_WEIGHT_UNITS).to_integral_value(ROUND_CEILING)))
        builder = TxBuilder().manually_selected_only().only_witness_utxo().fee_rate(rate).ordering(TxOrdering.UNTOUCHED)

        for coin in coins:
            place = OutPoint(txid=Txid.from_string(coin.place.tx_hash), vout=coin.place.output)
            spent = _spending(TxOut(value=Amount.from_sat(coin.satoshi), script_pubkey=own_script))
            builder = builder.add_foreign_utxo_with_sequence(place, spent, owner.max_weight_to_satisfy(), REPLACEABLE)

        builder = builder.drain_to(receiver) if payment.satoshi is None else builder.add_recipient(receiver, Amount.from_sat(payment.satoshi))

        try:
            return builder.finish(wallet)
        except CreateTxError.CoinSelection as error:
            raise NotEnoughError(str(error)) from None
        except CreateTxError.OutputBelowDustLimit:
            raise DustError from None
