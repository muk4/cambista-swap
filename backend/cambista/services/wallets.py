import asyncio
import contextlib
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.chains.base import TEST_WALLET_INDEX
from cambista.domain.funds import Wallet
from cambista.domain.refusal import ProviderDownError
from cambista.domain.service_wallet import ServiceWallet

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
        self._known: dict[ServiceWallet, Wallet] = {}
        self._refreshed_at: dict[ServiceWallet, datetime] = {}
        self._refreshes: dict[ServiceWallet, asyncio.Task[None]] = {}
        self._failing_since: dict[ServiceWallet, datetime] = {}

    def network(self, asset: str) -> ChainAdapter:
        network = self._networks.get(asset)

        if network is None:
            raise ProviderDownError(asset)

        return network

    def service_wallets(self) -> list[ServiceWallet]:
        payouts = [ServiceWallet(asset) for asset in self._networks]
        tests = [ServiceWallet(asset, is_test=True) for asset in self._config.test_wallets if asset in self._networks]

        return payouts + tests

    def address(self, wallet: ServiceWallet) -> str:
        network = self.network(wallet.asset)

        return network.deposit_address(TEST_WALLET_INDEX) if wallet.is_test else network.payout_address()

    async def ask(self, asset: str) -> Wallet:
        return await self._ask(ServiceWallet(asset))

    async def ask_test(self, asset: str) -> Wallet:
        return await self._ask(ServiceWallet(asset, is_test=True))

    async def shown(self, asset: str) -> Wallet | None:
        if asset not in self._networks:
            return None

        return await self.shown_wallet(ServiceWallet(asset), self._config.shown_balance_max_age_seconds, self._config.shown_balance_wait_seconds)

    async def shown_wallet(self, wallet: ServiceWallet, max_age_seconds: float, first_wait_seconds: float) -> Wallet | None:
        starts_a_refresh = not self._is_refreshing(wallet) and self._is_outdated(wallet, max_age_seconds)

        if starts_a_refresh:
            self._refreshed_at[wallet] = self._clock()
            self._refreshes[wallet] = asyncio.create_task(self._refresh(wallet))

        if starts_a_refresh or (wallet not in self._known and self._is_refreshing(wallet)):
            wait_seconds = self._config.shown_balance_wait_seconds if wallet in self._known else first_wait_seconds
            await asyncio.wait({self._refreshes[wallet]}, timeout=wait_seconds)

        return self._known.get(wallet)

    def is_unreadable(self, wallet: ServiceWallet, seconds: float) -> bool:
        since = self._failing_since.get(wallet)

        return since is not None and self._clock() - since >= timedelta(seconds=seconds)

    async def stop(self, wait_seconds: float) -> None:
        refreshes = [refresh for refresh in self._refreshes.values() if not refresh.done()]

        for refresh in refreshes:
            refresh.cancel()

        if refreshes:
            await asyncio.wait(refreshes, timeout=wait_seconds)

    async def _ask(self, wallet: ServiceWallet) -> Wallet:
        network = self.network(wallet.asset)
        address = self.address(wallet)
        asked_at = self._clock()

        try:
            async with asyncio.timeout(self._config.network_timeout_seconds):
                balance = await network.balance(address)
        except Exception as error:
            self._failing_since.setdefault(wallet, asked_at)
            logger.exception("The balance of the %s %s wallet was not read", wallet.asset, "test" if wallet.is_test else "payout")
            raise ProviderDownError(wallet.asset) from error

        self._failing_since.pop(wallet, None)
        read = Wallet(balance, asked_at - timedelta(seconds=self._config.settled_payout_margin_seconds))
        known = self._known.get(wallet)

        if known is None or known.settled_before <= read.settled_before:
            self._known[wallet] = read
            self._refreshed_at[wallet] = asked_at

        return read

    def _is_refreshing(self, wallet: ServiceWallet) -> bool:
        return wallet in self._refreshes and not self._refreshes[wallet].done()

    def _is_outdated(self, wallet: ServiceWallet, max_age_seconds: float) -> bool:
        refreshed_at = self._refreshed_at.get(wallet)

        return refreshed_at is None or (self._clock() - refreshed_at).total_seconds() >= max_age_seconds

    async def _refresh(self, wallet: ServiceWallet) -> None:
        with contextlib.suppress(ProviderDownError):
            await self._ask(wallet)
