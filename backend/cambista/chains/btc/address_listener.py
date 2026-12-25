import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING

from aiohttp import ClientError, WSMsgType
from pydantic import BaseModel, Field, ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from aiohttp import ClientWebSocketResponse

    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig

logger = logging.getLogger(__name__)


class News(BaseModel):
    addresses: dict[str, object] = Field(alias="multi-address-transactions", default_factory=dict[str, object])
    refusal: str | None = Field(alias="track-addresses-error", default=None)


class AddressListener:
    def __init__(self, provider: BitcoinProvider, config: BitcoinConfig, on_news: Callable[[str], None]) -> None:
        self._provider = provider
        self._config = config
        self._on_news = on_news
        self._wanted: tuple[str, ...] = ()
        self._listening: asyncio.Task[None] | None = None

    def follow(self, addresses: Collection[str]) -> None:
        self._wanted = tuple(sorted(addresses)[: self._config.tracked_addresses])

        if self._wanted and (self._listening is None or self._listening.done()):
            self._listening = asyncio.create_task(self._listen())

    async def close(self) -> None:
        if self._listening is not None:
            self._listening.cancel()

            with contextlib.suppress(asyncio.CancelledError):
                await self._listening

    async def _listen(self) -> None:
        while self._wanted:
            try:
                await self._stay_connected()
            except (ClientError, OSError, ValueError) as error:
                logger.info("The connection that tells about Bitcoin deposits broke, the addresses are read without it: %r", error)

            await asyncio.sleep(self._config.reconnect_seconds)

    async def _stay_connected(self) -> None:
        async with self._provider.socket() as socket:
            told: tuple[str, ...] = ()
            silent_seconds = 0.0
            is_asked = False

            while self._wanted:
                if told != self._wanted:
                    told = self._wanted
                    await socket.send_json({"track-addresses": told})

                if await self._hears(socket):
                    silent_seconds, is_asked = 0.0, False
                    continue

                silent_seconds += self._config.listen_seconds

                if silent_seconds >= self._config.ping_seconds:
                    if is_asked:
                        return

                    await socket.send_json({"action": "ping"})
                    silent_seconds, is_asked = 0.0, True

    async def _hears(self, socket: ClientWebSocketResponse) -> bool:
        try:
            message = await socket.receive(self._config.listen_seconds)
        except TimeoutError:
            return False

        if message.type is not WSMsgType.TEXT:
            lost = f"The provider ended the connection: {message.type.name}"
            raise ConnectionError(lost)

        with contextlib.suppress(ValidationError):
            self._tell(News.model_validate_json(message.data))

        return True

    def _tell(self, news: News) -> None:
        if news.refusal is not None:
            logger.warning("The provider does not tell about Bitcoin deposits, the addresses are read without it: %s", news.refusal)

        for address in news.addresses:
            self._on_news(address)
