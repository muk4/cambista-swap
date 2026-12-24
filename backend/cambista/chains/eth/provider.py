import asyncio
import logging
from typing import TYPE_CHECKING, Any, TypeGuard
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientResponseError, ClientTimeout
from web3 import AsyncHTTPProvider
from web3.exceptions import Web3Exception
from web3.types import RPCEndpoint

from cambista.chains.base import ProviderUnavailableError, WrongNetworkError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Mapping

    from web3.types import RPCResponse

BAD_REQUEST = 400
UNAVAILABLE_CODES = {429, -32001, -32002, -32005, -32603}


def is_record(answer: object) -> TypeGuard[Mapping[str, Any]]:
    return isinstance(answer, dict)


class ProviderRefusalError(Exception):
    def __init__(self, method: str, code: int, reason: str) -> None:
        super().__init__(f"{method} was refused with code {code}: {reason}")
        self.code = code
        self.reason = reason


class EthereumProvider:
    def __init__(self, url: str, timeout_seconds: float) -> None:
        logging.getLogger("web3").setLevel(logging.WARNING)
        self._secret = urlsplit(url).path.strip("/").rpartition("/")[2]
        self._timeout_seconds = timeout_seconds
        self._open: set[asyncio.Task[RPCResponse | ProviderUnavailableError | ProviderRefusalError]] = set()
        self._http = AsyncHTTPProvider(url, {"timeout": ClientTimeout(total=timeout_seconds)}, exception_retry_configuration=None)

    async def in_time[Answer](self, call: Awaitable[Answer]) -> Answer:
        try:
            async with asyncio.timeout(self._timeout_seconds):
                return await call
        except TimeoutError:
            message = f"The provider did not answer in {self._timeout_seconds} seconds"
            raise ProviderUnavailableError(message) from None

    async def ask(self, method: str, *question: object) -> Any:  # noqa: ANN401 - the answer of a provider can be anything
        answer = await self._post(method, question)

        if "result" in answer:
            return answer["result"]

        error = answer.get("error")

        if error is None or isinstance(error, str) or error["code"] in UNAVAILABLE_CODES:
            message = f"{method} was not answered: {self._without_secret(error)}"
            raise ProviderUnavailableError(message)

        raise ProviderRefusalError(method, error["code"], self._without_secret(error["message"]))

    async def number(self, method: str, *question: object) -> int:
        answer = await self._read(method, question)

        if not isinstance(answer, str) or not answer.startswith("0x"):
            raise self._unreadable(method)

        return int(answer, 16)

    async def record(self, method: str, *question: object) -> Mapping[str, Any] | None:
        answer = await self._read(method, question)

        if answer is None or is_record(answer):
            return answer

        raise self._unreadable(method)

    async def check_chain(self, expected: int) -> None:
        chain_id = await self.number("eth_chainId")

        if chain_id != expected:
            message = f"The Ethereum provider points to chain {chain_id} instead of {expected}"
            raise WrongNetworkError(message)

    async def close(self) -> None:
        for exchange in self._open:
            exchange.cancel()

        await self._http.disconnect()

    async def _read(self, method: str, question: tuple[object, ...]) -> Any:  # noqa: ANN401 - the answer of a provider can be anything
        try:
            return await self.ask(method, *question)
        except ProviderRefusalError as error:
            raise ProviderUnavailableError(str(error)) from None

    def _unreadable(self, method: str) -> ProviderUnavailableError:
        return ProviderUnavailableError(f"{method} was answered with something else than expected")

    def _without_secret(self, said: object) -> str:
        return str(said).replace(self._secret, "...") if self._secret else str(said)

    async def _post(self, method: str, question: tuple[object, ...]) -> RPCResponse:
        exchange = asyncio.create_task(self._exchange(method, question))
        self._open.add(exchange)
        exchange.add_done_callback(self._open.discard)
        answer = await asyncio.shield(exchange)

        if isinstance(answer, Exception):
            raise answer

        return answer

    async def _exchange(self, method: str, question: tuple[object, ...]) -> RPCResponse | ProviderUnavailableError | ProviderRefusalError:
        try:
            return await self._http.make_request(RPCEndpoint(method), list(question))
        except ClientResponseError as error:
            if error.status == BAD_REQUEST:
                return ProviderRefusalError(method, error.status, "bad request")

            return ProviderUnavailableError(f"{method} failed with status {error.status}")
        except (ClientError, OSError, ValueError, Web3Exception) as error:
            return ProviderUnavailableError(f"{method} failed: {type(error).__name__}")
