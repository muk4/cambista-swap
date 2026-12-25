import contextlib
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import httpx
from containers import container, wait_until
from json_rpc import JsonRpc

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence

BITCOIN_IMAGE = "bitcoin/bitcoin:32.1-alpine@sha256:224381ae4187734f81129983978b04ebeccea1f40085de18244e7e66c82237c0"
RPC_PORT = 18443
RPC_USER = "test"
VERBOSE = (True,)
MATURE_BLOCKS = 110
NODE_LIMITS = ["--cap-drop", "ALL", "--user", "65534", "--tmpfs", "/node:size=512m,mode=1777"]
NODE_COMMAND = " ".join(
    [
        "bitcoind -regtest -datadir=/node -server -rpcbind=0.0.0.0 -rpcallowip=0.0.0.0/0",
        f"-rpcuser={RPC_USER} -rpcpassword={{password}} -txindex -listen=0 -fallbackfee=0.0001 -printtoconsole=0",
    ]
)


def in_satoshi(amount: float) -> int:
    return int((Decimal(str(amount)) * 100_000_000).to_integral_value())


@dataclass(frozen=True)
class Seen:
    tx_hash: str
    spends: tuple[tuple[str, int], ...]
    outputs: tuple[tuple[str, int], ...]
    block: tuple[int, str, int] | None = None

    @classmethod
    def read(cls, content: Mapping[str, Any], block: tuple[int, str, int] | None = None) -> Seen:
        spends = tuple((source["txid"], source["vout"]) for source in content["vin"] if "txid" in source)
        outputs = tuple((output["scriptPubKey"].get("address", ""), in_satoshi(output["value"])) for output in content["vout"])

        return cls(content["txid"], spends, outputs, block)


class BitcoinControl(JsonRpc):
    def is_ready(self) -> bool:
        try:
            return self.ask("getblockchaininfo")["chain"] == "regtest"
        except httpx.HTTPError, AssertionError:
            return False

    def prepare(self) -> None:
        self.ask("createwallet", "somebody")
        self.mine_everything(MATURE_BLOCKS)

    def mine_everything(self, blocks: int = 1) -> None:
        self.ask("generatetoaddress", blocks, self.ask("getnewaddress"))

    def mine_without(self, left_out: set[str]) -> None:
        waiting: dict[str, Any] = self.ask("getrawmempool", *VERBOSE)
        ordered = sorted(waiting, key=lambda tx_hash: waiting[tx_hash]["ancestorcount"])
        skipped = {*left_out}

        for tx_hash in ordered:
            if skipped.intersection(waiting[tx_hash]["depends"]):
                skipped.add(tx_hash)

        self.ask("generateblock", self.ask("getnewaddress"), [tx_hash for tx_hash in ordered if tx_hash not in skipped])

    def mine_empty(self, blocks: int) -> None:
        for _ in range(blocks):
            self.ask("generateblock", self.ask("getnewaddress"), [])

    def find(self, tx_hash: str) -> Seen:
        content = self.ask("getrawtransaction", tx_hash, 1)
        height = self.ask("getblockheader", content["blockhash"])["height"] if content.get("confirmations") else 0

        return Seen.read(content, (height, content["blockhash"], content["blocktime"]) if height else None)

    def height(self) -> int:
        return self.ask("getblockcount")

    def block(self, height: int) -> list[Seen]:
        content = self.ask("getblock", self.ask("getblockhash", height), 2)

        return [Seen.read(transaction, (height, content["hash"], content["time"])) for transaction in content["tx"]]

    def waiting(self) -> list[Seen]:
        entries: dict[str, Any] = self.ask("getrawmempool", *VERBOSE)
        ordered = sorted(entries, key=lambda tx_hash: (entries[tx_hash]["time"], entries[tx_hash]["ancestorcount"]))

        return [Seen.read(content) for content in self.ask_all([("getrawtransaction", (tx_hash, 1)) for tx_hash in ordered])]

    def pay(self, outputs: Mapping[str, Decimal], **options: object) -> str:
        return self.ask("send", [{address: str(amount)} for address, amount in outputs.items()], None, "unset", None, {**options})["txid"]

    def pay_outputs(self, outputs: Sequence[tuple[str, Decimal]], spends: Sequence[tuple[str, int]], fee: Decimal) -> str:
        sources = [{"txid": tx_hash, "vout": output, "sequence": 0xFFFFFFFD} for tx_hash, output in spends]
        held = sum((self.coin(tx_hash, output) for tx_hash, output in spends), Decimal(0))
        change = held - fee - sum((amount for _, amount in outputs), Decimal(0))
        paid = [{address: str(amount)} for address, amount in outputs]
        raw_tx = self._raw([*paid, {self.ask("getrawchangeaddress"): str(change)}], sources)

        return self.ask("sendrawtransaction", self.ask("signrawtransactionwithwallet", raw_tx)["hex"])

    def _raw(self, outputs: Sequence[Mapping[str, str]], sources: Sequence[Mapping[str, object]]) -> str:
        addresses = [address for output in outputs for address in output]

        if len(addresses) == len({*addresses}):
            return self.ask("createrawtransaction", sources, outputs)

        singles = [self.ask("decoderawtransaction", self.ask("createrawtransaction", sources, [output]))["vout"][0] for output in outputs]
        raw_tx = bytes.fromhex(self.ask("createrawtransaction", sources, []))
        written = b"".join(
            in_satoshi(output["value"]).to_bytes(8, "little") + bytes([len(script := bytes.fromhex(output["scriptPubKey"]["hex"]))]) + script
            for output in singles
        )

        return (raw_tx[:-5] + bytes([len(outputs)]) + written + raw_tx[-4:]).hex()

    def coin(self, tx_hash: str, output: int) -> Decimal:
        content = self.ask("getrawtransaction", tx_hash, 1)

        return Decimal(str(content["vout"][output]["value"]))

    def free_coin(self) -> tuple[str, int]:
        coin = max(self.ask("listunspent", 1), key=lambda unspent: unspent["amount"])

        return coin["txid"], coin["vout"]

    def drop_blocks_from(self, height: int) -> None:
        blocks = [self.ask("getblock", self.ask("getblockhash", number), 2) for number in range(height, self.height() + 1)]
        self.ask("invalidateblock", blocks[0]["hash"])

        for transaction in [transaction for block in blocks for transaction in block["tx"][1:]]:
            with contextlib.suppress(AssertionError):
                self.ask("sendrawtransaction", transaction["hex"])


@contextmanager
def bitcoin_node() -> Generator[str]:
    password = secrets.token_hex(16)

    with container(BITCOIN_IMAGE, NODE_COMMAND.format(password=password), RPC_PORT, NODE_LIMITS) as (_, address):
        url = f"http://{RPC_USER}:{password}@{address}"
        control = BitcoinControl(url)

        try:
            wait_until("The Bitcoin node", control.is_ready)
            control.prepare()
        finally:
            control.close()

        yield url
