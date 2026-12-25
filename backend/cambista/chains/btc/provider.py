import time
from http import HTTPStatus
from typing import TYPE_CHECKING

from aiohttp import ClientError, ClientSession, ClientTimeout
from pydantic import ValidationError

from cambista.chains.base import ProviderUnavailableError, TryLaterError, WrongNetworkError, answer_within, failed_with_status
from cambista.chains.btc.answers import HASH, TRANSACTION
from cambista.chains.btc.refusal import is_a_page

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from aiohttp import ClientResponse, ClientWebSocketResponse
    from pydantic import TypeAdapter

    from cambista.chains.btc.answers import Transaction
    from cambista.config import BitcoinConfig

UNKNOWN_TRANSACTION = ("transaction not found", "no such mempool or blockchain transaction")
SHOWN_CHARACTERS = 300
PART_BYTES = 65_536


class RefusedRequestError(ProviderUnavailableError):
    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path} was refused: {reason}")
        self.reason = reason


class TooLongAnswerError(ProviderUnavailableError):
    def __init__(self, path: str, most_bytes: int) -> None:
        super().__init__(f"{path} was answered with more than {most_bytes} bytes, so the rest was not read")


class UnknownTransactionError(ProviderUnavailableError):
    pass


def _as_hash(path: str, said: str) -> str:
    try:
        return HASH.validate_python(said.lower())
    except ValidationError:
        message = f"{path} was answered with something else than a hash"
        raise ProviderUnavailableError(message) from None


class BitcoinProvider:
    def __init__(self, config: BitcoinConfig, now: Callable[[], float] = time.monotonic) -> None:
        self._config = config
        self.now = now
        self._pause_seconds = config.first_pause_seconds
        self._quiet_until = now()
        self._session: ClientSession | None = None

    @property
    def is_paused(self) -> bool:
        return self.now() < self._quiet_until

    async def in_time[Answer](self, call: Awaitable[Answer]) -> Answer:
        return await answer_within(self._config.call_seconds, call)

    async def ask[Answer](self, expected: TypeAdapter[Answer], path: str) -> Answer:
        said = await self.text(path)

        try:
            return expected.validate_json(said)
        except ValidationError:
            message = f"{path} was answered with something else than expected"
            raise ProviderUnavailableError(message) from None

    async def text(self, path: str) -> str:
        return await self._request("GET", path)

    async def block_hash(self, path: str) -> str:
        return _as_hash(path, await self.text(path))

    async def transaction(self, tx_hash: str) -> Transaction | None:
        try:
            found = await self.ask(TRANSACTION, f"/tx/{tx_hash}")
        except UnknownTransactionError:
            return None

        if found.tx_hash != tx_hash:
            message = f"The provider answered with {found.tx_hash} instead of {tx_hash}"
            raise ProviderUnavailableError(message)

        return found

    async def send(self, raw_tx: bytes) -> None:
        _as_hash("/tx", await self._request("POST", "/tx", raw_tx.hex()))

    async def check_genesis(self) -> None:
        genesis_hash = await self.block_hash("/block-height/0")

        if genesis_hash != self._config.genesis_hash:
            message = f"The Bitcoin provider points to the network with genesis hash {genesis_hash} instead of {self._config.genesis_hash}"
            raise WrongNetworkError(message)

    def socket(self) -> AbstractAsyncContextManager[ClientWebSocketResponse]:
        url = f"{self._config.provider_url.replace('http', 'ws', 1)}/v1/ws"

        return self._http().ws_connect(url, max_msg_size=self._config.most_answer_bytes)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    def _http(self) -> ClientSession:
        if self._session is None:
            self._session = ClientSession(timeout=ClientTimeout(total=self._config.call_seconds))

        return self._session

    async def _request(self, method: str, path: str, body: str | None = None) -> str:
        if self.is_paused:
            message = f"{path} was not asked, because the provider refused or lost requests a moment ago"
            raise TryLaterError(message)

        try:
            async with self._http().request(method, f"{self._config.provider_url}{path}", data=body) as response:
                status, said = response.status, await self._read(path, response)
        except (ClientError, OSError) as error:
            self._slow_down()
            message = f"{path} lost its connection: {type(error).__name__}"
            raise TryLaterError(message) from None

        if status == HTTPStatus.OK:
            self._pause_seconds = self._config.first_pause_seconds

            return said

        raise self._failure(path, status, said)

    async def _read(self, path: str, response: ClientResponse) -> str:
        said = bytearray()

        async for part in response.content.iter_chunked(PART_BYTES):
            said += part

            if len(said) > self._config.most_answer_bytes:
                response.close()
                raise TooLongAnswerError(path, self._config.most_answer_bytes)

        return said.decode(errors="replace").strip()

    def _failure(self, path: str, status: int, said: str) -> ProviderUnavailableError:
        if status == HTTPStatus.BAD_REQUEST:
            return RefusedRequestError(path, said[:SHOWN_CHARACTERS])

        if status == HTTPStatus.NOT_FOUND and not is_a_page(said) and any(phrase in said.lower() for phrase in UNKNOWN_TRANSACTION):
            return UnknownTransactionError(f"{path} is not known")

        self._slow_down()

        return failed_with_status(path, status)

    def _slow_down(self) -> None:
        self._quiet_until = self.now() + self._pause_seconds
        self._pause_seconds = min(2 * self._pause_seconds, self._config.longest_pause_seconds)
