from base64 import b64decode
from dataclasses import dataclass
from typing import Any, TypeGuard, override

from solders.transaction import Transaction

from cambista.chains.base import ProviderUnavailableError
from cambista.chains.sol.deposit_reader import CLOCK
from cambista.chains.sol.provider import FINALIZED, FailedSimulationError, SolanaProvider

HISTORY_SETTINGS = {**FINALIZED, "limit": 1000}
CONTENT_SETTINGS = {**FINALIZED, "encoding": "json", "maxSupportedTransactionVersion": 1}


@dataclass(frozen=True)
class Snapshot:
    slot: int
    answers: dict[str, object]


def is_record(answer: object) -> TypeGuard[dict[str, Any]]:
    return isinstance(answer, dict)


def wanted_slot(question: tuple[Any, ...]) -> int:
    return max((part.get("minContextSlot", 0) for part in question if is_record(part)), default=0)


class MempoolProvider(SolanaProvider):
    def __init__(self, url: str, timeout_seconds: float) -> None:
        super().__init__(url, timeout_seconds)
        self.waiting: dict[str, bytes] = {}
        self.outdated: Snapshot | None = None

    @override
    async def _answer(self, method: str, question: tuple[Any, ...]) -> Any:
        if method == "sendTransaction":
            return await self._take(*question)

        if self.outdated is None:
            return await super()._answer(method, question)

        return await self._answer_behind(self.outdated, method, question)

    async def _take(self, content: str, settings: dict[str, object]) -> str:
        asked = {"commitment": settings["preflightCommitment"], "encoding": "base64", "sigVerify": True, "minContextSlot": settings["minContextSlot"]}
        problem = (await self._answer("simulateTransaction", (content, asked)))["value"]["err"]

        if problem is not None:
            raise FailedSimulationError(problem)

        raw_tx = b64decode(content)
        signature = str(Transaction.from_bytes(raw_tx).signatures[0])
        self.waiting[signature] = raw_tx

        return signature

    async def _answer_behind(self, outdated: Snapshot, method: str, question: tuple[Any, ...]) -> Any:  # noqa: ANN401 - the answer of the validator can be anything
        if wanted_slot(question) > outdated.slot:
            message = f"{method} was not answered, code -32016: Minimum context slot has not been reached"
            raise ProviderUnavailableError(message)

        if method in outdated.answers:
            return outdated.answers[method]

        answer = await super()._answer(method, question)

        if method == "getSignaturesForAddress":
            return [row for row in answer if row["slot"] <= outdated.slot]

        if is_record(answer) and "context" in answer:
            return {"context": {"slot": outdated.slot}, "value": await self._value_behind(outdated.slot, method, question, answer["value"])}

        return answer

    async def _value_behind(self, slot: int, method: str, question: tuple[Any, ...], value: Any) -> Any:  # noqa: ANN401 - the answer of the validator can be anything
        if method == "getSignatureStatuses":
            return [status if status and status["slot"] <= slot else None for status in value]

        if method == "getBalance":
            return await self._balance_at(slot, question[0], value)

        if method == "getMultipleAccounts":
            return [await self._account_at(slot, address, account) for address, account in zip(question[0], value, strict=True)]

        return value

    async def _account_at(self, slot: int, address: str, account: dict[str, Any] | None) -> dict[str, Any] | None:
        if address == CLOCK:
            return account

        now = account or {"lamports": 0, "data": ["", "base64"]}

        return {**now, "lamports": await self._balance_at(slot, address, now["lamports"])}

    async def _balance_at(self, slot: int, address: str, balance: int) -> int:
        rows = await super()._answer("getSignaturesForAddress", (address, HISTORY_SETTINGS))
        newer = [row["signature"] for row in rows if row["slot"] > slot]

        if not newer:
            return balance

        transaction = await super()._answer("getTransaction", (newer[-1], CONTENT_SETTINGS))
        position = transaction["transaction"]["message"]["accountKeys"].index(address)

        return transaction["meta"]["preBalances"][position]
