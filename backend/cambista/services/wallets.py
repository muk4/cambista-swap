import asyncio
import contextlib
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.chains.base import TEST_WALLET_INDEX
from cambista.domain.funds import Wallet
from cambista.domain.refusal import ProviderDownError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from cambista.chains.base import ChainAdapter
    from cambista.config import Config

logger = logging.getLogger(__name__)


class Wallets:
    def __init__(self, config: Config, networks: Mapping[str, ChainAdapter], clock: Callable[[], datetime]) -> None:
        self._config = config
        self._networks = networks
        self._clock = clock
        self._known: dict[str, Wallet] = {}
        self._refreshed_at: dict[str, datetime] = {}
        self._refreshes: dict[str, asyncio.Task[None]] = {}

    def network(self, asset: str) -> ChainAdapter:
        network = self._networks.get(asset)

        if network is None:
            raise ProviderDownError(asset)

        return network

    async def ask(self, asset: str) -> Wallet:
        asked_at = self._clock()
        wallet = await self._read(asset, self.network(asset).payout_address(), asked_at)
        known = self._known.get(asset)

        if known is None or known.settled_before <= wallet.settled_before:
            self._known[asset] = wallet
            self._refreshed_at[asset] = asked_at

        return wallet

    async def ask_test(self, asset: str) -> Wallet:
        return await self._read(asset, self.network(asset).deposit_address(TEST_WALLET_INDEX), self._clock())

    async def shown(self, asset: str) -> Wallet | None:
        if asset not in self._networks:
            return None

        starts_a_refresh = not self._is_refreshing(asset) and self._is_outdated(asset)

        if starts_a_refresh:
            self._refreshed_at[asset] = self._clock()
            self._refreshes[asset] = asyncio.create_task(self._refresh(asset))

        if starts_a_refresh or (asset not in self._known and self._is_refreshing(asset)):
            await asyncio.wait({self._refreshes[asset]}, timeout=self._config.shown_balance_wait_seconds)

        return self._known.get(asset)

    async def stop(self, wait_seconds: float) -> None:
        refreshes = [refresh for refresh in self._refreshes.values() if not refresh.done()]

        for refresh in refreshes:
            refresh.cancel()

        if refreshes:
            await asyncio.wait(refreshes, timeout=wait_seconds)

    async def _read(self, asset: str, address: str, asked_at: datetime) -> Wallet:
        try:
            async with asyncio.timeout(self._config.network_timeout_seconds):
                balance = await self.network(asset).balance(address)
        except Exception as error:
            logger.exception("The balance of %s in %s was not read", address, asset)
            raise ProviderDownError(asset) from error

        return Wallet(balance, asked_at - timedelta(seconds=self._config.settled_payout_margin_seconds))

    def _is_refreshing(self, asset: str) -> bool:
        return asset in self._refreshes and not self._refreshes[asset].done()

    def _is_outdated(self, asset: str) -> bool:
        refreshed_at = self._refreshed_at.get(asset)

        return refreshed_at is None or (self._clock() - refreshed_at).total_seconds() >= self._config.shown_balance_max_age_seconds

    async def _refresh(self, asset: str) -> None:
        with contextlib.suppress(ProviderDownError):
            await self.ask(asset)
