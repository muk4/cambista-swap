import asyncio
import contextlib
import logging
import os
import random
import sys
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from chain_audit import Outflow, ethereum_outflows, solana_outflows
from database_session import first_column, session
from dying_network import DEATHS, MONEY_DEATHS, exit_code
from httpx import AsyncClient, TransportError
from serving import eventually
from solders.keypair import Keypair
from swapping import ETH_TO_SOL, GOOD_TOKEN, SOL_TO_ETH
from test_startup import free_port

import cambista
from cambista.chains.base import TEST_WALLET_INDEX
from cambista.config import OFFER

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from controlled_network import ControlledNetwork
    from local_ethereum import LocalEthereum
    from local_solana import LocalSolana

pytestmark = [pytest.mark.anyio, pytest.mark.local_only]

logger = logging.getLogger(__name__)

FIXED_SEED = 31
RUN_SECONDS = 150
ALIVE_AT_MOST_SECONDS = 1.5
WAITING_FOR_ITS_DEATH_SECONDS = 8
LEAST_LIVES = 14
QUIET_SECONDS = 2
TICK_SECONDS = 0.2
MOST_FEE = Decimal("0.005")
EXAMPLE_AMOUNT = Decimal("0.00125")
FAUCET_AMOUNT = Decimal("0.00625")
EXAMPLE_PAYOUT = Decimal("0.02425")
FAUCET_ADDRESS = f"0x{'f' * 40}"


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "seed" in metafunc.fixturenames:
        metafunc.parametrize("seed", metafunc.config.getoption("--restart-seed") or [FIXED_SEED])


@dataclass
class Order:
    pair: dict[str, str]
    deposit: Decimal
    payout: Decimal | None
    payout_address: str
    refund_address: str
    starts_after: float
    is_paid_twice: bool = False
    deposits_sent: int = 0

    @property
    def deposit_asset(self) -> str:
        return self.pair["deposit_asset"]

    @property
    def payout_asset(self) -> str:
        return self.pair["payout_asset"]


def fresh_address(asset: str, chance: random.Random) -> str:
    return f"0x{chance.randbytes(20).hex()}" if asset == "ETH" else str(Keypair.from_seed(chance.randbytes(32)).pubkey())


def orders(chance: random.Random) -> list[Order]:
    def order(pair: dict[str, str], deposit: str, payout: str | None, *, is_paid_twice: bool = False) -> Order:
        addresses = fresh_address(pair["payout_asset"], chance), fresh_address(pair["deposit_asset"], chance)
        paid = None if payout is None else Decimal(payout)

        return Order(pair, Decimal(deposit), paid, *addresses, chance.uniform(0, 20), is_paid_twice)

    return [
        order(ETH_TO_SOL, "0.01", "0.194", is_paid_twice=True),
        order(SOL_TO_ETH, "0.1", "0.00485", is_paid_twice=True),
        order(ETH_TO_SOL, "0.5", None),
        order(SOL_TO_ETH, "0.1", "0.00485"),
    ]


@dataclass
class Servers:
    environment: dict[str, str]
    listening: list[int] = field(default_factory=list[int])
    kills: int = 0
    deaths: Counter[str] = field(default_factory=Counter[str])

    @asynccontextmanager
    async def server(self, dies_at: str = "", skipped: int = 0) -> AsyncGenerator[asyncio.subprocess.Process]:
        port = free_port()
        arguments = ["-m", "uvicorn", "killed_server:create", "--factory", "--port", str(port), "--log-level", "warning"]
        environment = {**self.environment, "DIES_AT": dies_at, "DIES_AFTER": str(skipped)}
        process = await asyncio.create_subprocess_exec(sys.executable, *arguments, env=environment)

        try:
            await self._wait_until_it_listens(process, port)

            yield process
        finally:
            with contextlib.suppress(ValueError):
                self.listening.remove(port)

            if process.returncode is None:
                self.kills += 1
                process.kill()

            await process.wait()

    async def keep_restarting(self, chance: random.Random) -> None:
        others = [death for death in DEATHS if death not in MONEY_DEATHS]
        due = [(death, 0) for death in chance.sample(MONEY_DEATHS, len(MONEY_DEATHS))]
        due += [(death, chance.randrange(3)) for death in chance.sample((*others, *MONEY_DEATHS), len(DEATHS))]

        for life in count():
            if not due and life >= LEAST_LIVES:
                break

            dies_at, skipped = due.pop(0) if due and life % 2 == 0 else ("", 0)
            seconds = WAITING_FOR_ITS_DEATH_SECONDS if dies_at else chance.uniform(0, ALIVE_AT_MOST_SECONDS)

            async with self.server(dies_at, skipped) as process:
                await ended_within(process, seconds)

            if dies_at and process.returncode == exit_code(dies_at):
                self.deaths[dies_at] += 1
            elif dies_at:
                due.append((dies_at, 0))

        async with self.server() as process:
            await process.wait()

    async def add_a_second_copy_now_and_then(self, chance: random.Random) -> None:
        while True:
            await asyncio.sleep(chance.uniform(1, 4))

            async with self.server() as process:
                await ended_within(process, chance.uniform(0, ALIVE_AT_MOST_SECONDS))

    async def ask(self, path: str, body: dict[str, str]) -> str:
        if not self.listening:
            return "no server is listening"

        try:
            async with AsyncClient(base_url=f"http://127.0.0.1:{self.listening[-1]}", timeout=10) as client:
                return (await client.post(path, json=body)).text
        except TransportError as error:
            return repr(error)

    async def _wait_until_it_listens(self, process: asyncio.subprocess.Process, port: int) -> None:
        async with AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            while process.returncode is None:
                try:
                    await client.get("/health")
                except TransportError:
                    await asyncio.sleep(0.05)
                else:
                    self.listening.append(port)

                    return


async def ended_within(process: asyncio.subprocess.Process, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(seconds):
            await process.wait()


@dataclass
class Visitors:
    database_url: str
    networks: dict[str, ControlledNetwork]
    servers: Servers
    orders: list[Order]
    last_answers: dict[str, str] = field(default_factory=dict[str, str])

    async def use_the_service(self) -> None:
        started = asyncio.get_running_loop().time()

        async def is_a_server_listening() -> bool:
            return bool(self.servers.listening)

        await eventually(is_a_server_listening)

        while not await self._is_all_done():
            for order in self.orders:
                if asyncio.get_running_loop().time() - started >= order.starts_after:
                    await self._go_on(order)

            await self._ask_for_the_example()
            await self._claim_coins()
            await self.mine_for(TICK_SECONDS)

    async def mine_for(self, seconds: float) -> None:
        for network in self.networks.values():
            network.mine()

        await asyncio.sleep(seconds)

    async def _is_all_done(self) -> bool:
        unfinished = "SELECT count(*) FROM payments WHERE status <> 'confirmed'"

        if await first_column(self.database_url, unfinished) != [0]:
            return False

        return await first_column(self.database_url, "SELECT count(*) FROM payments") == [len(self._expected_payments())]

    async def _go_on(self, order: Order) -> None:
        async with session(self.database_url) as database:
            swap = await database.fetchrow("SELECT deposit_address, status FROM swaps WHERE payout_address = $1", order.payout_address)

        if swap is None:
            body = {**ETH_TO_SOL, **order.pair, "payout_address": order.payout_address, "refund_address": order.refund_address}
            self.last_answers["swap"] = await self.servers.ask("/swaps", body)
        elif order.deposits_sent == 0 or (order.is_paid_twice and order.deposits_sent == 1 and swap["status"] != "waiting_deposit"):
            self.networks[order.deposit_asset].pay(swap["deposit_address"], order.deposit)
            order.deposits_sent += 1

    async def _ask_for_the_example(self) -> None:
        if await first_column(self.database_url, "SELECT count(*) FROM swaps WHERE is_example") == [0]:
            body = {"rate_type": "floating", "turnstile_token": GOOD_TOKEN}
            self.last_answers["example"] = await self.servers.ask("/swaps/example", body)

    async def _claim_coins(self) -> None:
        if await first_column(self.database_url, "SELECT count(*) FROM faucet_claims") == [0]:
            body = {"asset": "ETH", "address": FAUCET_ADDRESS, "turnstile_token": GOOD_TOKEN}
            self.last_answers["faucet"] = await self.servers.ask("/faucet", body)

    def _expected_payments(self) -> list[tuple[str, str, str | None]]:
        expected: list[tuple[str, str, str | None]] = [
            ("faucet", "ETH", FAUCET_ADDRESS),
            ("example_deposit", "ETH", None),
            ("payout", "SOL", self.networks["SOL"].deposit_address(TEST_WALLET_INDEX)),
            ("sweep", "ETH", self.networks["ETH"].payout_address()),
        ]

        for order in self.orders:
            if order.payout is None:
                expected.append(("refund", order.deposit_asset, order.refund_address))
            else:
                collected_to = self.networks[order.deposit_asset].payout_address()
                expected.append(("payout", order.payout_asset, order.payout_address))
                expected.append(("sweep", order.deposit_asset, collected_to))

            if order.is_paid_twice:
                expected.append(("refund", order.deposit_asset, order.refund_address))

        return expected

    async def assert_each_payment_left_once(self) -> None:
        async with session(self.database_url) as database:
            payments = await database.fetch("""
                SELECT payments.kind, payments.asset, payments.status, payments.to_address, payments.amount AS queued,
                    payment_txs.tx_hash, payment_txs.amount, swaps.deposit_index, swaps.payout_address
                FROM payments LEFT JOIN payment_txs ON payment_txs.payment_id = payments.id LEFT JOIN swaps ON swaps.id = payments.swap_id
                ORDER BY payments.id
            """)
            last_index = await database.fetchval("SELECT max(deposit_index) FROM swaps")

        recorded = {one["tx_hash"]: self._recorded(one) for one in payments if one["tx_hash"]}
        left = self._left_our_wallets(last_index)
        assert left == recorded
        assert Counter((one["kind"], one["asset"], self._receiver(one)) for one in payments) == Counter(self._expected_payments())
        assert {one["status"] for one in payments} == {"confirmed"}
        assert len(recorded) == len(payments)

        for one in payments:
            self._assert_the_amounts(one, left[one["tx_hash"]].fee)

    def _recorded(self, payment: Any) -> Outflow:  # noqa: ANN401 - a row of the database
        receiver = OFFER.asset(payment["asset"]).same_address(payment["to_address"])

        return Outflow(self._sender(payment), receiver, payment["amount"])

    def _receiver(self, payment: Any) -> str | None:  # noqa: ANN401 - a row of the database
        return None if payment["kind"] == "example_deposit" else payment["to_address"]

    def _sender(self, payment: Any) -> str:  # noqa: ANN401 - a row of the database
        network = self.networks[payment["asset"]]

        if payment["kind"] in {"refund", "sweep"}:
            return network.deposit_address(payment["deposit_index"])

        return network.deposit_address(TEST_WALLET_INDEX) if payment["kind"] == "example_deposit" else network.payout_address()

    def _left_our_wallets(self, last_index: int) -> dict[str, Outflow]:
        eth: LocalEthereum = self.networks["ETH"]  # pyright: ignore[reportAssignmentType]
        sol: LocalSolana = self.networks["SOL"]  # pyright: ignore[reportAssignmentType]
        ethereum, solana = (
            [network.payout_address(), *(network.deposit_address(index) for index in range(last_index + 3))] for network in (eth, sol)
        )

        return {**ethereum_outflows(eth, ethereum), **solana_outflows(sol, solana)}

    def _assert_the_amounts(self, payment: Any, fee: Decimal) -> None:  # noqa: ANN401 - a row of the database
        order = next((order for order in self.orders if order.payout_address == payment["payout_address"]), None)
        deposited = EXAMPLE_AMOUNT if order is None else order.deposit
        kind, queued, sent = payment["kind"], payment["queued"], payment["amount"]

        if kind in {"refund", "sweep"}:
            assert deposited <= queued <= (deposited if kind == "refund" else deposited + MOST_FEE), f"{kind} of {queued} from {deposited}"
            assert 0 < sent == queued - fee, f"{kind} sent {sent} of {queued} with a fee of {fee}"
        else:
            payouts = {"faucet": FAUCET_AMOUNT, "example_deposit": EXAMPLE_AMOUNT, "payout": EXAMPLE_PAYOUT if order is None else order.payout}
            assert (queued, sent) == (payouts[kind], payouts[kind])


def server_environment(database_url: str, eth: LocalEthereum, sol: LocalSolana) -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(Path(cambista.__path__[0]).parent), str(Path(__file__).parent)]),
        "DATABASE_URL": database_url,
        "ANVIL_URL": eth.anvil.url,
        "SOLANA_URL": sol.control.url,
        "SOLANA_GENESIS_HASH": sol.settings.genesis_hash,
        "SOLANA_KEY_SHIFT": str(sol.shift),
    }


async def test_killing_the_server_at_random_moments_pays_everything_exactly_once(
    database_url: str, networks: dict[str, ControlledNetwork], seed: int
) -> None:
    servers = Servers(server_environment(database_url, networks["ETH"], networks["SOL"]))  # pyright: ignore[reportArgumentType]
    visitors = Visitors(database_url, networks, servers, orders(random.Random(f"{seed} visitors")))  # noqa: S311 - a repeatable test

    try:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(RUN_SECONDS), asyncio.TaskGroup() as group:
                restarts = group.create_task(servers.keep_restarting(random.Random(f"{seed} restarts")))  # noqa: S311 - a repeatable test
                copies = group.create_task(servers.add_a_second_copy_now_and_then(random.Random(f"{seed} copies")))  # noqa: S311 - a repeatable test
                await visitors.use_the_service()
                restarts.cancel()
                copies.cancel()

        async with servers.server():
            for _ in range(int(QUIET_SECONDS / TICK_SECONDS)):
                await visitors.mine_for(TICK_SECONDS)

        await visitors.assert_each_payment_left_once()
    finally:
        logger.info("Seed %s: %s kills from outside, died at %s, last answers %s", seed, servers.kills, dict(servers.deaths), visitors.last_answers)

    assert set(MONEY_DEATHS) <= set(servers.deaths), f"seed {seed}: the server died only {dict(servers.deaths)}"
