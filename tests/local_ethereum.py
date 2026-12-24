from contextlib import asynccontextmanager, contextmanager
from itertools import count
from typing import TYPE_CHECKING, Any, override

import httpx
from containers import container, wait_until

from cambista.chains.base import ProviderUnavailableError
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.network import EthereumNetwork
from cambista.chains.eth.provider import EthereumProvider, is_record
from cambista.chains.eth.wei import from_wei, to_wei
from cambista.chains.eth_address import is_eth_address
from cambista.config import MEMORY_WALLET_FUNDS, EthereumConfig

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator, Mapping
    from decimal import Decimal

    from cambista.chains.base import Deposit, SignedTx, Transfer, TxState

ANVIL_IMAGE = "ghcr.io/foundry-rs/foundry:v1.11.0"
ANVIL_PORT = 8545
PAYOUT_SEED = "test test test test test test test test test test test junk"
DEPOSIT_SEED = "legal winner thank year wave sausage worth useful legal winner thank yellow"
SOMEBODY = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc"
SOMEBODY_ELSE = "0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f"
PLAIN_TRANSFER_GAS = 21_000
REFUSING_CODE = "0x60006000fd"
SETTINGS = EthereumConfig()
THROUGHPUT_UNITS = {"eth_blockNumber": 10, "eth_getBlockReceipts": 500}
UNITS_IN_10_SECONDS = 3000
ANVIL_COMMAND = f"anvil --host 0.0.0.0 --chain-id {SETTINGS.chain_id} --hardfork amsterdam --no-mining --quiet"


class AnvilControl:
    def __init__(self, url: str) -> None:
        self.url = url
        self._client = httpx.Client(base_url=url)
        self._ids = count()

    def ask(self, method: str, *question: object) -> Any:  # noqa: ANN401 - the answer of Anvil can be anything
        return self.ask_all([(method, question)])[0]

    def ask_all(self, questions: list[tuple[str, tuple[object, ...]]]) -> list[Any]:
        if not questions:
            return []

        asked = [{"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": question} for method, question in questions]
        answers = {answer["id"]: answer for answer in self._client.post("/", json=asked).raise_for_status().json()}

        for answer in answers.values():
            assert "error" not in answer, answer["error"]

        return [answers[question["id"]]["result"] for question in asked]

    def close(self) -> None:
        self._client.close()

    def is_ready(self) -> bool:
        try:
            return self.ask("eth_chainId") == hex(SETTINGS.chain_id)
        except httpx.TransportError:
            return False


@contextmanager
def anvil() -> Generator[str]:
    with container(ANVIL_IMAGE, ANVIL_COMMAND, ANVIL_PORT) as (_, address):
        url = f"http://{address}"
        wait_until("Anvil", AnvilControl(url).is_ready)

        yield url


class LaggingProvider(EthereumProvider):
    def __init__(self, url: str, timeout_seconds: float) -> None:
        super().__init__(url, timeout_seconds)
        self.outdated_head: int | None = None
        self.forgotten: set[str] = set()
        self.lost_answers: set[str] = set()
        self.extra_gas = 0
        self.block_age_seconds = 0
        self.answers_between_outages = 0
        self._answers = 0
        self.units_left: int | None = None

    @override
    async def ask(self, method: str, *question: object) -> Any:
        if question and str(question[0]) in self.forgotten:
            return None

        self._answers += 1
        self._use_units(method)

        if self.answers_between_outages and self._answers % self.answers_between_outages == 0:
            message = "the provider is down for a moment"
            raise ProviderUnavailableError(message)

        if self.outdated_head is None:
            return await self._ask_now(method, question)

        return await self._ask_behind(self.outdated_head, method, question)

    def _use_units(self, method: str) -> None:
        if self.units_left is None:
            return

        self.units_left -= THROUGHPUT_UNITS.get(method, 20)

        if self.units_left < 0:
            message = f"{method} failed with status 429"
            raise ProviderUnavailableError(message)

    async def _ask_now(self, method: str, question: tuple[object, ...]) -> Any:  # noqa: ANN401 - the answer of Anvil can be anything
        answer = await super().ask(method, *question)

        if method in self.lost_answers:
            message = "the answer was lost"
            raise ProviderUnavailableError(message)

        return hex(int(answer, 16) + self.extra_gas) if method == "eth_estimateGas" else answer

    async def _ask_behind(self, head: int, method: str, question: tuple[object, ...]) -> Any:  # noqa: ANN401 - the answer of Anvil can be anything
        if method == "eth_blockNumber":
            return hex(head)

        if method == "eth_getBlockByNumber" and int(str(question[0]), 16) > head:
            return None

        if method in {"eth_getTransactionCount", "eth_getBalance"}:
            question = (question[0], self._known_block(method, str(question[1]), head))

        answer = await super().ask(method, *question)
        is_newer = is_record(answer) and method.startswith("eth_getTransaction") and int(answer["blockNumber"] or "0x0", 16) > head

        return None if is_newer else self._aged(answer) if method == "eth_getBlockByNumber" else answer

    def _aged(self, block: Mapping[str, Any]) -> dict[str, Any]:
        return {**block, "timestamp": hex(int(block["timestamp"], 16) - self.block_age_seconds)}

    def _known_block(self, method: str, asked: str, head: int) -> str:
        if asked in {"latest", "pending"}:
            return hex(head)

        if int(asked, 16) > head:
            message = f"{method}: header not found"
            raise ProviderUnavailableError(message)

        return asked


class LocalEthereum(EthereumNetwork):
    def __init__(self, url: str, settings: EthereumConfig = SETTINGS) -> None:
        payout_keys, deposit_keys = EthereumKeys("PAYOUT_SEED", PAYOUT_SEED), EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED)
        self.provider = LaggingProvider(url, settings.call_seconds)
        super().__init__(self.provider, payout_keys, deposit_keys, is_eth_address, settings)
        self.anvil = AnvilControl(url)
        self.forced_states: dict[str, TxState] = {}
        self.refused_addresses: set[str] = set()
        self._forgotten: dict[str, str] = {}

    @property
    def funds(self) -> Decimal:
        return from_wei(int(self.anvil.ask("eth_getBalance", self.payout_address(), "latest"), 16))

    @funds.setter
    def funds(self, funds: Decimal) -> None:
        self.anvil.ask("anvil_setBalance", self.payout_address(), hex(to_wei(funds)))

    @property
    def fee(self) -> Decimal:
        return from_wei(int(int(self.anvil.ask("eth_gasPrice"), 16) * SETTINGS.fee_multiplier) * PLAIN_TRANSFER_GAS)

    @fee.setter
    def fee(self, fee: Decimal) -> None:
        gas_price = int(to_wei(fee) // PLAIN_TRANSFER_GAS / SETTINGS.fee_multiplier)
        tip = int(self.anvil.ask("eth_maxPriorityFeePerGas"), 16)
        self.anvil.ask("anvil_setNextBlockBaseFeePerGas", hex(max(0, gas_price - tip)))

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        for address in self.refused_addresses:
            self.anvil.ask("anvil_setCode", address, REFUSING_CODE)

        return await super().sign(transfer)

    @override
    async def deposit_state(self, deposit: Deposit) -> TxState:
        return self.forced_states.get(deposit.tx_hash) or await super().deposit_state(deposit)

    @override
    async def tx_state(self, tx: SignedTx) -> TxState:
        return self.forced_states.get(tx.tx_hash) or await super().tx_state(tx)

    async def send(self, transfer: Transfer) -> SignedTx:
        tx = await self.sign(transfer)
        await self.broadcast(tx)

        return tx

    def pay(self, address: str, amount: Decimal) -> str:
        payer = SOMEBODY_ELSE if self._forgotten else SOMEBODY

        return self.anvil.ask("eth_sendTransaction", {"from": payer, "to": address, "value": hex(to_wei(amount))})

    def mine(self, blocks: int = 1) -> None:
        if blocks > 0:
            self.anvil.ask("anvil_mine", hex(blocks))

    def forget(self, tx_hash: str) -> None:
        self._forgotten[tx_hash] = self.anvil.ask("eth_getRawTransactionByHash", tx_hash)
        receipt = self.anvil.ask("eth_getTransactionReceipt", tx_hash)

        if receipt is not None:
            head = int(self.anvil.ask("eth_blockNumber"), 16)
            self.anvil.ask("anvil_rollback", head - int(receipt["blockNumber"], 16) + 1)

        self.anvil.ask("anvil_dropTransaction", tx_hash)

    def bring_back(self, tx_hash: str) -> None:
        self.anvil.ask("eth_sendRawTransaction", self._forgotten[tx_hash])

    def fall_behind(self) -> None:
        self.provider.outdated_head = int(self.anvil.ask("eth_blockNumber"), 16)

    def catch_up(self) -> None:
        self.provider.outdated_head = None

    def held(self, address: str) -> Decimal:
        return from_wei(int(self.anvil.ask("eth_getBalance", address, "pending"), 16))

    def received(self, address: str) -> dict[str, Decimal]:
        head = int(self.anvil.ask("eth_blockNumber"), 16)
        blocks = self.anvil.ask_all([("eth_getBlockByNumber", (block, True)) for block in [*map(hex, range(head + 1)), "pending"]])
        transfers = {
            transaction["hash"]: from_wei(int(transaction["value"], 16))
            for block in blocks
            for transaction in block["transactions"]
            if transaction["to"] == address.lower()
        }
        receipts = self.anvil.ask_all([("eth_getTransactionReceipt", (tx_hash,)) for tx_hash in transfers])

        return {
            tx_hash: amount
            for (tx_hash, amount), receipt in zip(transfers.items(), receipts, strict=True)
            if receipt is None or receipt["status"] == "0x1"
        }


@asynccontextmanager
async def local_ethereum(url: str, settings: EthereumConfig = SETTINGS) -> AsyncGenerator[LocalEthereum]:
    network = LocalEthereum(url, settings)
    network.anvil.ask("anvil_reset")
    network.funds = MEMORY_WALLET_FUNDS
    network.mine()

    try:
        yield network
    finally:
        await network.close()
        network.anvil.close()
