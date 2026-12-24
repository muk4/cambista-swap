import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.domain.funds import Wallet
from cambista.domain.refusal import ProviderDownError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from cambista.chains.base import ChainAdapter
    from cambista.config import Config

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Shown:
    wallet: Wallet | None
    asked_at: datetime


class Wallets:
    def __init__(self, config: Config, networks: Mapping[str, ChainAdapter], clock: Callable[[], datetime]) -> None:
        self._config = config
        self._networks = networks
        self._clock = clock
        self._shown: dict[str, _Shown] = {}
        self._one_at_a_time = {asset: asyncio.Lock() for asset in networks}

    def network(self, asset: str) -> ChainAdapter:
        network = self._networks.get(asset)

        if network is None:
            raise ProviderDownError(asset)

        return network

    async def ask(self, asset: str) -> Wallet:
        network = self.network(asset)

        settled_before = self._clock() - timedelta(seconds=self._config.settled_payout_margin_seconds)

        try:
            async with asyncio.timeout(self._config.network_timeout_seconds):
                balance = await network.balance(network.payout_address())
        except Exception as error:
            logger.exception("The balance of the %s payout wallet was not read", asset)
            raise ProviderDownError(asset) from error

        return Wallet(balance, settled_before)

    async def shown(self, asset: str) -> Wallet | None:
        if asset not in self._networks:
            return None

        async with self._one_at_a_time[asset]:
            shown = self._shown.get(asset)
            now = self._clock()

            if shown is None or (now - shown.asked_at).total_seconds() >= self._config.shown_balance_max_age_seconds:
                shown = _Shown(await self._ask_or_do_without(asset), now)
                self._shown[asset] = shown

        return shown.wallet

    async def _ask_or_do_without(self, asset: str) -> Wallet | None:
        try:
            return await self.ask(asset)
        except ProviderDownError:
            return None
