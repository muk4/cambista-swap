import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.db.commitments import read_commitments
from cambista.db.prices import read_prices
from cambista.domain.amounts import round_down
from cambista.domain.days import day_start
from cambista.domain.funds import free_funds
from cambista.domain.refusal import ProviderDownError
from cambista.domain.service_wallet import is_low, usd_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from decimal import Decimal

    from asyncpg.pool import PoolConnectionProxy

    from cambista.config import Config
    from cambista.db.database import Database
    from cambista.domain.funds import Wallet
    from cambista.domain.service_wallet import ServiceWallet
    from cambista.services.wallets import Wallets


@dataclass(frozen=True)
class WalletState:
    wallet: ServiceWallet
    address: str
    balance: Decimal
    value_usd: Decimal
    free: Decimal | None
    is_low: bool


class WalletStates:
    def __init__(self, database: Database, config: Config, wallets: Wallets, clock: Callable[[], datetime]) -> None:
        self._database = database
        self._config = config
        self._wallets = wallets
        self._clock = clock

    async def read(self) -> list[WalletState]:
        wallets = self._wallets.service_wallets()
        max_age, first_wait = self._config.shown_balance_max_age_seconds, self._config.network_timeout_seconds
        balances = await asyncio.gather(*(self._wallets.shown_wallet(wallet, max_age, first_wait) for wallet in wallets))
        read: list[tuple[ServiceWallet, Wallet]] = []

        for wallet, balance in zip(wallets, balances, strict=True):
            if balance is None:
                raise ProviderDownError(wallet.asset)

            read.append((wallet, balance))

        async with self._database.connection() as connection:
            prices_usd = await read_prices(connection)

            return [await self._state(connection, wallet, balance, prices_usd) for wallet, balance in read]

    async def _state(self, connection: PoolConnectionProxy, wallet: ServiceWallet, balance: Wallet, prices_usd: Mapping[str, Decimal]) -> WalletState:
        price = prices_usd[wallet.asset]
        free = None

        if not wallet.is_test:
            commitments = await read_commitments(connection, wallet.asset, day_start(self._clock()), balance)
            decimals = self._config.offer.asset(wallet.asset).decimals
            free = round_down(free_funds(self._config.offer, commitments, balance), decimals)

        return WalletState(
            wallet=wallet,
            address=self._wallets.address(wallet),
            balance=balance.balance,
            value_usd=round_down(usd_value(balance.balance, price), 0),
            free=free,
            is_low=is_low(balance.balance, price, self._config.low_balance_usd),
        )
