import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any, TypeGuard
from urllib.parse import urlsplit

from aiohttp import ClientConnectionError, ClientError, ClientPayloadError, ClientResponseError, ClientTimeout
from web3 import AsyncHTTPProvider
from web3.exceptions import Web3Exception
from web3.types import RPCEndpoint

from cambista.chains.base import ProviderUnavailableError, TryLaterError, WrongNetworkError, answer_within, failed_with_answer, failed_with_status
from cambista.chains.eth.refusals import is_refusal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Mapping

HEX_NUMBER = re.compile("0x[0-9a-fA-F]+")
TEXT_FIELDS = {
    "eth_getTransactionReceipt": ("transactionHash", "blockNumber", "blockHash", "status"),
    "eth_getBlockByNumber": ("hash", "parentHash", "timestamp"),
    "eth_getTransactionByHash": ("hash",),
}


def is_record(answer: object) -> TypeGuard[Mapping[str, Any]]:
    return isinstance(answer, dict)


def is_list(answer: object) -> TypeGuard[list[object]]:
    return isinstance(answer, list)


def has_text(record: Mapping[str, object], fields: tuple[str, ...]) -> bool:
    return all(isinstance(record.get(field), str) for field in fields)


def records(answer: object, fields: tuple[str, ...]) -> list[Mapping[str, Any]]:
    listed = answer if is_list(answer) else [None]
    readable = [one for one in listed if is_record(one) and has_text(one, fields)]

    if len(readable) < len(listed):
        message = "The provider answered with something else than a list of the expected records"
        raise ProviderUnavailableError(message)

    return readable


def quantity(answer: object) -> int:
    if isinstance(answer, str) and HEX_NUMBER.fullmatch(answer):
        return int(answer, 16)

    message = "The provider answered with something else than a number"
    raise ProviderUnavailableError(message)


class ProviderRefusalError(Exception):
    def __init__(self, method: str, reason: str) -> None:
        super().__init__(f"{method} was refused: {reason}")
        self.reason = reason


class EthereumProvider:
    def __init__(self, url: str, timeout_seconds: float) -> None:
        logging.getLogger("web3").setLevel(logging.WARNING)
        self._secret = urlsplit(url).path.strip("/").rpartition("/")[2]
        self._timeout_seconds = timeout_seconds
        self._open: set[asyncio.Task[Mapping[str, Any] | ProviderUnavailableError]] = set()
        self._http = AsyncHTTPProvider(url, {"timeout": ClientTimeout(total=timeout_seconds)}, exception_retry_configuration=None)

    async def in_time[Answer](self, call: Awaitable[Answer], seconds: float | None = None) -> Answer:
        return await answer_within(seconds or self._timeout_seconds, call)

    async def ask(self, method: str, *question: object) -> Any:  # noqa: ANN401 - the answer of a provider can be anything
        answer = await self._post(method, question)

        if "result" in answer:
            return answer["result"]

        error = answer.get("error")
        reason = self._without_secret(error)
        code, said = (error.get("code"), str(error.get("message"))) if is_record(error) else (None, "")

        if is_refusal(code, said):
            raise ProviderRefusalError(method, reason)

        message = f"{method} was not answered: {reason}"
        raise failed_with_answer(message, code, said)

    async def number(self, method: str, *question: object) -> int:
        return quantity(await self._read(method, question))

    async def record(self, method: str, *question: object) -> Mapping[str, Any] | None:
        answer = await self._read(method, question)

        if answer is None or (is_record(answer) and has_text(answer, TEXT_FIELDS[method])):
            return answer

        message = f"{method} was answered with something else than expected"
        raise ProviderUnavailableError(message)

    async def block_receipts(self, block_hash: str) -> list[Mapping[str, Any]]:
        return records(await self._read("eth_getBlockReceipts", (block_hash,)), TEXT_FIELDS["eth_getTransactionReceipt"])

    async def send(self, raw_tx: bytes) -> None:
        quantity(await self.ask("eth_sendRawTransaction", f"0x{raw_tx.hex()}"))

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

    def _without_secret(self, said: object) -> str:
        return str(said).replace(self._secret, "...") if self._secret else str(said)

    async def _post(self, method: str, question: tuple[object, ...]) -> Mapping[str, Any]:
        exchange = asyncio.create_task(self._exchange(method, question))
        self._open.add(exchange)
        exchange.add_done_callback(self._open.discard)
        answer = await asyncio.shield(exchange)

        if isinstance(answer, Exception):
            raise answer

        return answer

    async def _exchange(self, method: str, question: tuple[object, ...]) -> Mapping[str, Any] | ProviderUnavailableError:
        try:
            answer: object = await self._http.make_request(RPCEndpoint(method), list(question))
        except ClientResponseError as error:
            return failed_with_status(method, error.status)
        except (ClientConnectionError, ClientPayloadError) as error:
            return TryLaterError(f"{method} lost its connection: {type(error).__name__}")
        except (ClientError, OSError, ValueError, Web3Exception) as error:
            return ProviderUnavailableError(f"{method} failed: {type(error).__name__}")

        return answer if is_record(answer) else ProviderUnavailableError(f"{method} was answered with something else than an object")
