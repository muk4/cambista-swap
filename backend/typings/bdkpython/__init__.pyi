from enum import Enum

class AddressParseError(Exception): ...

class CreateTxError(Exception):
    class CoinSelection(CreateTxError): ...  # noqa: N818 - named by the library
    class OutputBelowDustLimit(CreateTxError): ...  # noqa: N818 - named by the library

class Network(Enum):
    BITCOIN = 0
    TESTNET = 1
    TESTNET4 = 2
    SIGNET = 3
    REGTEST = 4

class NetworkKind(Enum):
    MAIN = 0
    TEST = 1

class TxOrdering(Enum):
    SHUFFLE = 0
    UNTOUCHED = 1

class Script:
    def __init__(self, raw_output_script: bytes) -> None: ...

class Address:
    def __init__(self, address: str, network: Network) -> None: ...
    @classmethod
    def from_script(cls, script: Script, network: Network) -> Address: ...
    def script_pubkey(self) -> Script: ...

class Amount:
    @classmethod
    def from_sat(cls, satoshi: int) -> Amount: ...
    def to_sat(self) -> int: ...

class FeeRate:
    @classmethod
    def from_sat_per_kwu(cls, sat_kwu: int) -> FeeRate: ...

class Txid:
    @classmethod
    def from_string(cls, text: str, /) -> Txid: ...

class OutPoint:
    txid: Txid
    vout: int
    def __init__(self, *, txid: Txid, vout: int) -> None: ...

class TxOut:
    value: Amount
    script_pubkey: Script
    def __init__(self, *, value: Amount, script_pubkey: Script) -> None: ...

class TxIn:
    previous_output: OutPoint
    sequence: int

class Input:
    def __init__(
        self,
        *,
        non_witness_utxo: Transaction | None,
        witness_utxo: TxOut | None,
        partial_sigs: dict[str, bytes],
        sighash_type: str | None,
        redeem_script: Script | None,
        witness_script: Script | None,
        bip32_derivation: dict[str, object],
        final_script_sig: Script | None,
        final_script_witness: list[bytes] | None,
        ripemd160_preimages: dict[str, bytes],
        sha256_preimages: dict[str, bytes],
        hash160_preimages: dict[str, bytes],
        hash256_preimages: dict[str, bytes],
        tap_key_sig: bytes | None,
        tap_script_sigs: dict[object, bytes],
        tap_scripts: dict[object, object],
        tap_key_origins: dict[str, object],
        tap_internal_key: str | None,
        tap_merkle_root: str | None,
        proprietary: dict[object, bytes],
        unknown: dict[object, bytes],
    ) -> None: ...

class Transaction:
    def __init__(self, transaction_bytes: bytes) -> None: ...
    def compute_txid(self) -> Txid: ...
    def serialize(self) -> bytes: ...
    def vsize(self) -> int: ...
    def input(self) -> list[TxIn]: ...
    def output(self) -> list[TxOut]: ...

class Psbt:
    def extract_tx(self) -> Transaction: ...
    def fee(self) -> int: ...

class SignOptions:
    def __init__(
        self,
        *,
        trust_witness_utxo: bool,
        assume_height: int | None,
        allow_all_sighashes: bool,
        try_finalize: bool,
        sign_with_tap_internal_key: bool,
        allow_grinding: bool,
    ) -> None: ...

class Mnemonic:
    @classmethod
    def from_string(cls, mnemonic: str) -> Mnemonic: ...

class DerivationPath:
    def __init__(self, path: str) -> None: ...

class DescriptorSecretKey:
    def __init__(self, network_kind: NetworkKind, mnemonic: Mnemonic, password: str | None) -> None: ...
    def derive(self, path: DerivationPath) -> DescriptorSecretKey: ...

class Descriptor:
    def __init__(self, descriptor: str, network_kind: NetworkKind) -> None: ...
    def derive_address(self, index: int, network: Network) -> Address: ...
    def max_weight_to_satisfy(self) -> int: ...

class Persister:
    @classmethod
    def new_in_memory(cls) -> Persister: ...

class Wallet:
    @classmethod
    def create_single(cls, descriptor: Descriptor, network: Network, persister: Persister, lookahead: int) -> Wallet: ...
    def sign(self, psbt: Psbt, sign_options: SignOptions | None = None) -> bool: ...

class TxBuilder:
    def manually_selected_only(self) -> TxBuilder: ...
    def only_witness_utxo(self) -> TxBuilder: ...
    def fee_rate(self, fee_rate: FeeRate) -> TxBuilder: ...
    def ordering(self, ordering: TxOrdering) -> TxBuilder: ...
    def add_foreign_utxo_with_sequence(self, outpoint: OutPoint, psbt_input: Input, satisfaction_weight: int, sequence: int) -> TxBuilder: ...
    def add_recipient(self, script: Script, amount: Amount) -> TxBuilder: ...
    def drain_to(self, script: Script) -> TxBuilder: ...
    def finish(self, wallet: Wallet) -> Psbt: ...
