import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING

import asyncpg
import pytest
from bitcoin_switch import WITH_BITCOIN
from database_session import first_column, session
from interfering_network import Crash
from serving import PATIENCE_SECONDS, PRICES
from swapping import GOOD_TOKEN, PAYOUT_SOL, REFUND_ETH, Clock, create, swapping

from cambista.bot_check.memory import MemoryBotCheck
from cambista.config import Config
from cambista.db.database import Database
from cambista.main import Outside, memory_networks, network_work
from cambista.prices.memory import MemoryPrices

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence

    from asyncpg.pool import PoolConnectionProxy
    from controlled_network import ControlledNetwork
    from httpx import AsyncClient

    from cambista.chains.base import ChainAdapter

NEVER_SECONDS = 3600
IS_ANOTHER_SESSION_WAITING_FOR_THIS_ONE = """
    SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
"""


@dataclass(frozen=True)
class Copy:
    loops: Mapping[str, Callable[[], Awaitable[None]]]

    async def work(self) -> None:
        for loop in self.loops.values():
            await loop()

    async def find_deposits(self, asset: str = "ETH") -> None:
        await self.loops[f"{asset} deposit loop"]()

    async def pay_out(self, asset: str = "SOL") -> None:
        await self.loops[f"{asset} payment loop"]()


@dataclass(frozen=True)
class Stage:
    database_url: str
    client: AsyncClient
    networks: dict[str, ControlledNetwork]
    clock: Clock
    config: Config = field(default_factory=lambda: Config(database_url="", offer=WITH_BITCOIN))

    @asynccontextmanager
    async def copy(self, config: Config | None = None, /, **networks: ChainAdapter) -> AsyncGenerator[Copy]:
        settings = replace(config or self.config, database_url=self.database_url, database_connect_timeout_seconds=PATIENCE_SECONDS)
        database = Database(settings)
        await database.open()

        try:
            outside = Outside(MemoryPrices(PRICES), MemoryBotCheck(GOOD_TOKEN), {**self.networks, **networks}, self.clock)

            yield Copy(network_work(database, settings, outside))
        finally:
            await database.close()

    @asynccontextmanager
    async def pooled_session(self) -> AsyncGenerator[PoolConnectionProxy]:
        async with asyncpg.create_pool(self.database_url, min_size=1, max_size=1) as pool, pool.acquire() as connection:
            yield connection

    async def create(self, **changes: str) -> dict[str, str]:
        return (await create(self.client, **changes)).json()

    async def read(self, swap: Mapping[str, str]) -> dict[str, object]:
        return (await self.client.get(f"/swaps/{swap['id']}")).json()

    async def status(self, swap: Mapping[str, str]) -> object:
        return (await self.read(swap))["status"]

    async def log(self, swap: Mapping[str, str]) -> list[str]:
        events = (await self.client.get(f"/swaps/{swap['id']}/events")).json()

        return [" ".join([event["type"], *(value for _, value in sorted(event["data"].items()))]) for event in events]

    def deposit(self, swap: Mapping[str, str], amount: str | None = None) -> str:
        return self.networks[swap["deposit_asset"]].pay(swap["deposit_address"], Decimal(amount or swap["deposit_amount"]))

    def paid_out(self, swap: Mapping[str, str]) -> list[str]:
        return [str(amount.normalize()) for amount in self.networks[swap["payout_asset"]].received(swap["payout_address"]).values()]

    def refunded(self, swap: Mapping[str, str]) -> list[str]:
        refund_address = REFUND_ETH if swap["deposit_asset"] == "ETH" else PAYOUT_SOL

        return [format(amount.normalize(), "f") for amount in self.networks[swap["deposit_asset"]].received(refund_address).values()]

    async def queue_and_sign(self, copy: Copy, swap: Mapping[str, str], amount: str | None = None) -> None:
        self.deposit(swap, amount)
        self.networks[swap["deposit_asset"]].mine(6)
        await copy.find_deposits(swap["deposit_asset"])
        await copy.pay_out(swap["payout_asset"] if amount is None else swap["deposit_asset"])

    async def queue_payout(self, copy: Copy, **changes: str) -> dict[str, str]:
        return await self._queue_payment(copy, None, changes)

    async def queue_refund(self, copy: Copy, received: str = "0.5", **changes: str) -> dict[str, str]:
        return await self._queue_payment(copy, received, changes)

    async def _queue_payment(self, copy: Copy, amount: str | None, changes: dict[str, str]) -> dict[str, str]:
        swap = await self.create(**changes)
        self.deposit(swap, amount)
        self.networks[swap["deposit_asset"]].mine(6)
        await copy.find_deposits(swap["deposit_asset"])

        return swap

    async def finish(self, copy: Copy, passes: int = 4) -> None:
        for _ in range(passes):
            await copy.work()

            for network in self.networks.values():
                network.mine(6)

    @asynccontextmanager
    async def crash_on_writing(self, table: str, sqlstate: str = "P0001") -> AsyncGenerator[None]:
        async with session(self.database_url) as owner:
            crash = f"BEGIN RAISE EXCEPTION 'crash' USING ERRCODE = '{sqlstate}'; END"
            await owner.execute(f"CREATE FUNCTION crash() RETURNS trigger LANGUAGE plpgsql AS $$ {crash} $$")
            await owner.execute(f"CREATE TRIGGER crash BEFORE INSERT OR UPDATE ON {table} EXECUTE FUNCTION crash()")

            yield

            await owner.execute("DROP FUNCTION crash CASCADE")

    async def assert_a_read_crashes_on(self, copy: Copy, table: str) -> None:
        async with self.crash_on_writing(table):
            with pytest.raises(asyncpg.RaiseError):
                await copy.find_deposits()

    async def work_through_crashes(self, copy: Copy, table: str) -> None:
        for loop in ("ETH deposit loop", "ETH deposit loop", "ETH payment loop", "ETH payment loop"):
            async with self.crash_on_writing(table):
                await asyncio.gather(copy.loops[loop](), return_exceptions=True)

            await copy.loops[loop]()
            self.networks["ETH"].mine(6)

    async def crash_and_restart(self, network: ChainAdapter) -> list[object]:
        async with self.copy(ETH=network) as crashing:
            with pytest.raises(Crash):
                await self.finish(crashing)

        saved = await self.tx_hashes()

        async with self.copy() as restarted:
            await self.finish(restarted, passes=5)

        return saved

    async def work_in_two_copies(self, networks: Sequence[ChainAdapter]) -> None:
        async with self.copy(ETH=networks[0]) as old, self.copy(ETH=networks[1]) as new:
            for blocks in (0, 6, 0, 6):
                self.networks["ETH"].mine(blocks)
                await asyncio.gather(*(loop() for copy in (old, new) for loop in copy.loops.values()))

            await asyncio.gather(old.work(), new.work())

    async def note_deposit_as_an_older_copy(self, swap: Mapping[str, str], tx_hash: str, amount: str, *, is_main: bool) -> None:
        async with session(self.database_url) as older_copy:
            await older_copy.execute(
                """
                INSERT INTO deposits (swap_id, tx_hash, amount, is_main, state, confirmations, detected_at)
                VALUES ($1, $2, $3, $4, 'pending', 0, now())
                """,
                swap["id"],
                tx_hash,
                Decimal(amount),
                is_main,
            )

    async def set_price(self, asset: str, usd: str) -> None:
        async with session(self.database_url) as owner:
            await owner.execute("UPDATE prices SET price_usd = $2 WHERE asset = $1", asset, Decimal(usd))

    async def tx_hashes(self) -> list[object]:
        return await self.column("SELECT tx_hash FROM payment_txs ORDER BY id")

    async def tx_hashes_for_users(self) -> list[object]:
        query = "SELECT tx_hash FROM payment_txs JOIN payments ON payments.id = payment_id WHERE kind <> 'sweep' ORDER BY payment_txs.id"

        return await self.column(query)

    async def column(self, query: str) -> list[object]:
        return await first_column(self.database_url, query)


async def wait_until_blocked(owner: asyncpg.Connection, waiting: asyncio.Task[object]) -> None:
    async with asyncio.timeout(10):
        while not waiting.done() and not await owner.fetchval(IS_ANOTHER_SESSION_WAITING_FOR_THIS_ONE):
            pass


@asynccontextmanager
async def staged(database_url: str, networks: dict[str, ControlledNetwork] | None = None) -> AsyncGenerator[Stage]:
    networks = networks or {**memory_networks(WITH_BITCOIN)}
    clock = Clock()
    outside = Outside(MemoryPrices(PRICES), MemoryBotCheck(GOOD_TOKEN), networks, clock)

    server = Config(database_url="", offer=WITH_BITCOIN, workers_start_delay_seconds=NEVER_SECONDS, database_connect_timeout_seconds=PATIENCE_SECONDS)

    async with swapping(database_url, outside=outside, config=server) as client:
        yield Stage(database_url, client, networks, clock)
