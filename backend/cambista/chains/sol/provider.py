import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import TypeAdapter, ValidationError
from solana.exceptions import SolanaRpcException
from solana.rpc.async_http_provider import AsyncHTTPProvider
from solana.rpc.jsonrpc import JsonRpcRequest, JsonRpcResponseEnvelope

from cambista.chains.base import ProviderUnavailableError, WrongNetworkError, answer_within
from cambista.chains.sol.answers import HASH, Seen, Simulation

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from solana.rpc.jsonrpc import JsonRpcErrorObject

TALKATIVE_LOGGERS = ("httpx2", "httpcore2", "solana")
FAILED_SIMULATION = -32002
BEHIND = {-32005, -32016}
FAILURE = TypeAdapter(Simulation)
FINALIZED = {"commitment": "finalized"}
CONFIRMED = {"commitment": "confirmed"}


class FailedSimulationError(ProviderUnavailableError):
    def __init__(self, problem: object) -> None:
        super().__init__(f"The simulation failed: {problem}")
        self.problem = problem


class NodeBehindError(ProviderUnavailableError):
    pass


class SolanaProvider:
    def __init__(self, url: str, timeout_seconds: float) -> None:
        for name in TALKATIVE_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)

        self._secret = urlsplit(url).path.strip("/").rpartition("/")[2]
        self._timeout_seconds = timeout_seconds
        self._http = AsyncHTTPProvider(url, timeout=timeout_seconds, http2=False, max_transport_retries=0)

    async def in_time[Answer](self, call: Awaitable[Answer]) -> Answer:
        return await answer_within(self._timeout_seconds, call)

    async def ask[Answer](self, expected: TypeAdapter[Answer], method: str, *question: object) -> Answer:
        try:
            return expected.validate_python(await self._answer(method, question))
        except ValidationError:
            message = f"{method} was answered with something else than expected"
            raise ProviderUnavailableError(message) from None

    async def seen[Value](self, expected: TypeAdapter[Seen[Value]], method: str, *question: object, since_slot: int = 0) -> Seen[Value]:
        answer = await self.ask(expected, method, *question)

        if answer.context.slot < since_slot:
            message = f"The provider is behind: {method} was answered at slot {answer.context.slot}, before slot {since_slot}"
            raise NodeBehindError(message)

        return answer

    async def check_genesis(self, expected: str) -> None:
        genesis_hash = await self.ask(HASH, "getGenesisHash")

        if genesis_hash != expected:
            message = f"The Solana provider points to the network with genesis hash {genesis_hash} instead of {expected}"
            raise WrongNetworkError(message)

    async def close(self) -> None:
        await self._http.close()

    async def _answer(self, method: str, question: tuple[object, ...]) -> Any:  # noqa: ANN401 - the answer of a provider can be anything
        try:
            said = await self._http.make_request_unparsed(JsonRpcRequest(method=method, params=question))
        except SolanaRpcException as error:
            message = f"{method} was not answered: {type(error.__cause__).__name__}"
            raise ProviderUnavailableError(message) from None

        answer = JsonRpcResponseEnvelope.model_validate_json(said)

        if answer.error is not None:
            raise self._failure(method, answer.error)

        return answer.result

    def _failure(self, method: str, error: JsonRpcErrorObject) -> ProviderUnavailableError:
        if error.code == FAILED_SIMULATION:
            try:
                return FailedSimulationError(FAILURE.validate_python(error.data).err)
            except ValidationError:
                pass

        reason = error.message.replace(self._secret, "...") if self._secret else error.message

        kind = NodeBehindError if error.code in BEHIND else ProviderUnavailableError

        return kind(f"{method} was not answered, code {error.code}: {reason}")
