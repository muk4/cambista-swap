import time
from base64 import b64encode
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from containers import container, docker, wait_until
from json_rpc import JsonRpc
from solders.hash import Hash
from solders.message import Message
from solders.transaction import Transaction

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence

    from solders.instruction import Instruction
    from solders.keypair import Keypair

VALIDATOR_IMAGE = "cambista-test-validator"
VALIDATOR_PORT = 8899
VALIDATOR_COMMAND = "solana-test-validator --ledger /ledger/data --quiet --bind-address $(hostname -i) --limit-blockstore-size 10000"
VALIDATOR_LIMITS = [
    *("--cap-drop", "ALL"),
    *("--user", "65534"),
    *("--security-opt", "seccomp=unconfined"),
    *("--tmpfs", "/ledger:size=1g,mode=1777"),
]
FINALIZATION_SECONDS = 20
FINALIZED = {"commitment": "finalized"}


class SolanaControl(JsonRpc):
    def is_ready(self) -> bool:
        try:
            return self.ask("getSlot", FINALIZED) > 0
        except httpx.TransportError:
            return False

    def balance(self, address: str) -> int:
        return self.ask("getBalance", address, FINALIZED)["value"]

    def sign(self, instructions: Sequence[Instruction], signers: Sequence[Keypair]) -> Transaction:
        blockhash = Hash.from_string(self.ask("getLatestBlockhash", FINALIZED)["value"]["blockhash"])

        return Transaction(signers, Message(instructions, signers[0].pubkey()), blockhash)

    def send(self, *transactions: bytes) -> list[str]:
        settings = {"encoding": "base64", "skipPreflight": True}
        signatures = [self.ask("sendTransaction", b64encode(transaction).decode(), settings) for transaction in transactions]
        self.wait_for(signatures)

        return signatures

    def wait_for(self, signatures: Iterable[str], level: str = "finalized") -> None:
        waiting = list(signatures)
        deadline = time.monotonic() + FINALIZATION_SECONDS

        while waiting and any(status is None or status["confirmationStatus"] not in {level, "finalized"} for status in self._statuses(waiting)):
            if time.monotonic() > deadline:
                pytest.fail(f"The validator did not bring {waiting} to the level {level} in {FINALIZATION_SECONDS} seconds")

            time.sleep(0.02)

    def airdrop(self, address: str, lamports: int) -> str:
        return self.ask("requestAirdrop", address, lamports)

    def transaction(self, signature: str) -> Any:  # noqa: ANN401 - the answer of the validator can be anything
        return self.ask("getTransaction", signature, {**FINALIZED, "encoding": "jsonParsed", "maxSupportedTransactionVersion": 1})

    def _statuses(self, signatures: list[str]) -> list[Any]:
        return self.ask("getSignatureStatuses", signatures)["value"]


@contextmanager
def validator() -> Generator[str]:
    docker("build", "--quiet", "--tag", VALIDATOR_IMAGE, str(Path(__file__).parent / "solana_validator"))

    with container(VALIDATOR_IMAGE, VALIDATOR_COMMAND, VALIDATOR_PORT, VALIDATOR_LIMITS) as (_, address):
        control = SolanaControl(f"http://{address}")

        try:
            wait_until("The Solana validator", control.is_ready)
        finally:
            control.close()

        yield control.url
