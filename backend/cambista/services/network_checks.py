import asyncio
import logging
from typing import TYPE_CHECKING

from cambista.chains.base import WrongNetworkError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from cambista.chains.base import ChainAdapter

logger = logging.getLogger(__name__)


class NetworkChecks:
    def __init__(
        self,
        networks: Mapping[str, ChainAdapter],
        timeout_seconds: float,
        retry_seconds: float,
        on_silence: Callable[[str], Awaitable[None]],
        on_wrong: Callable[[], None],
    ) -> None:
        self._networks = networks
        self._timeout_seconds = timeout_seconds
        self._retry_seconds = retry_seconds
        self._on_silence = on_silence
        self._on_wrong = on_wrong
        self._passed = {asset: asyncio.Event() for asset in networks}
        self._retries: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        await asyncio.gather(*map(self._check, self._networks))

        for asset, passed in self._passed.items():
            if not passed.is_set():
                retries = asyncio.create_task(self._check_until_passed(asset))
                retries.add_done_callback(self._report_wrong)
                self._retries.append(retries)

    def has_passed(self, asset: str) -> bool:
        return self._passed[asset].is_set()

    async def wait_until_passed(self, asset: str) -> None:
        await self._passed[asset].wait()

    async def stop(self, wait_seconds: float) -> None:
        for retries in self._retries:
            retries.cancel()

        if self._retries:
            await asyncio.wait(self._retries, timeout=wait_seconds)

    async def _check_until_passed(self, asset: str) -> None:
        while not self._passed[asset].is_set():
            await asyncio.sleep(self._retry_seconds)
            await self._check(asset)

            if not self._passed[asset].is_set():
                await self._note_silence(asset)

    async def _note_silence(self, asset: str) -> None:
        try:
            await self._on_silence(asset)
        except Exception as error:  # noqa: BLE001 - the network is asked again also when the database does not work yet
            logger.warning("It was not saved that the %s network does not answer: %r", asset, error)

    async def _check(self, asset: str) -> None:
        try:
            async with asyncio.timeout(self._timeout_seconds):
                await self._networks[asset].check_testnet()
        except WrongNetworkError:
            raise
        except Exception as error:  # noqa: BLE001 - any failure to answer means the network is down
            logger.warning("The %s network does not answer, so its loops wait until it does: %r", asset, error)
        else:
            self._passed[asset].set()
            logger.info("%s is on", asset)

    def _report_wrong(self, retries: asyncio.Task[None]) -> None:
        if not retries.cancelled() and (error := retries.exception()) is not None:
            logger.critical("A network is not a test network, so the server stops", exc_info=error)
            self._on_wrong()
