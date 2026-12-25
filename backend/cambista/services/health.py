import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.chain_state import read_down_networks
from cambista.db.database import DATABASE_ERRORS, Database
from cambista.db.health_events import read_health_events
from cambista.db.payments import read_stuck_networks
from cambista.db.prices import are_prices_older, read_prices
from cambista.domain.health import HealthCode, Problem
from cambista.domain.service_wallet import is_low

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from decimal import Decimal

    from cambista.config import Config
    from cambista.domain.funds import Wallet
    from cambista.domain.service_wallet import ServiceWallet
    from cambista.services.health_journal import HealthJournal
    from cambista.services.loop_watch import LoopWatch
    from cambista.services.migrations import Migrations
    from cambista.services.wallets import Wallets

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HealthReport:
    is_database_up: bool
    low_wallets: tuple[str, ...] = ()
    problems: tuple[Problem, ...] = ()


DOWN = HealthReport(is_database_up=False)


@dataclass(frozen=True)
class Monitored:
    wallets: Wallets
    journal: HealthJournal
    loops: LoopWatch
    clock: Callable[[], datetime]
    has_passed_its_check: Callable[[str], bool]


@dataclass(frozen=True)
class _Stored:
    stuck: tuple[Problem, ...]
    events: set[Problem]
    prices_usd: Mapping[str, Decimal]
    are_prices_stale: bool
    down_networks: set[str]


class Health:
    def __init__(self, database: Database, migrations: Migrations, config: Config, monitored: Monitored) -> None:
        self._database = database
        self._migrations = migrations
        self._config = config
        self._monitored = monitored
        self._probes: set[asyncio.Task[_Stored]] = set()

    async def report(self) -> HealthReport:
        if not self._migrations.is_done:
            return DOWN

        since = self._monitored.clock() - timedelta(seconds=self._config.health_window_seconds)
        wallets = [wallet for wallet in self._monitored.wallets.service_wallets() if self._monitored.has_passed_its_check(wallet.asset)]
        stored, balances = await asyncio.gather(self._probe(since), self._read_balances(wallets))

        if stored is None:
            return DOWN

        await self._note_what_is_wrong_now(stored, wallets)
        recent = stored.events | self._monitored.journal.remembered(since)
        low = tuple(
            str(wallet)
            for wallet, balance in zip(wallets, balances, strict=True)
            if balance is not None and is_low(balance.balance, stored.prices_usd[wallet.asset], self._config.low_balance_usd)
        )

        return HealthReport(is_database_up=True, low_wallets=low, problems=(*stored.stuck, *sorted(recent)))

    async def _probe(self, since: datetime) -> _Stored | None:
        probe = asyncio.create_task(self._look(since))
        self._probes.add(probe)
        probe.add_done_callback(self._forget)
        answered, _ = await asyncio.wait({probe}, timeout=self._config.health_timeout_seconds)

        if not answered:
            probe.cancel()
            logger.warning("The database did not answer in %s seconds", self._config.health_timeout_seconds)

            return None

        try:
            return probe.result()
        except DATABASE_ERRORS as error:
            logger.warning("The database is down: %r", error)

            return None

    async def _look(self, since: datetime) -> _Stored:
        await self._database.ping()
        offered = {asset.code for asset in self._config.offer.offered}

        async with self._database.connection() as connection:
            return _Stored(
                stuck=tuple(Problem(HealthCode.QUEUE_STUCK, network) for network in await read_stuck_networks(connection) if network in offered),
                events={event for event in await read_health_events(connection, since) if event.network in {"", *offered}},
                prices_usd=await read_prices(connection),
                are_prices_stale=await are_prices_older(connection, offered, self._config.stale_prices_seconds),
                down_networks=offered & await read_down_networks(connection),
            )

    async def _read_balances(self, wallets: list[ServiceWallet]) -> list[Wallet | None]:
        max_age, wait = self._config.health_balance_max_age_seconds, self._config.shown_balance_wait_seconds

        return await asyncio.gather(*(self._monitored.wallets.shown_wallet(wallet, max_age, wait) for wallet in wallets))

    async def _note_what_is_wrong_now(self, stored: _Stored, wallets: list[ServiceWallet]) -> None:
        wrong = [Problem(HealthCode.RATES_STALE)] if stored.are_prices_stale else []
        wrong += [Problem(HealthCode.PROVIDER_DOWN, network) for network in stored.down_networks]
        wrong += [
            Problem(HealthCode.BALANCE_UNKNOWN, wallet.asset)
            for wallet in wallets
            if self._monitored.wallets.is_unreadable(wallet, self._config.unreadable_balance_seconds)
        ]
        await self._monitored.journal.note_all([*wrong, *self._monitored.loops.stopped_loops()])

    def _forget(self, probe: asyncio.Task[_Stored]) -> None:
        self._probes.discard(probe)

        if not probe.cancelled():
            probe.exception()
