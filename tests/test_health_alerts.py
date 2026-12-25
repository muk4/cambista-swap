import asyncio
import time
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

import pytest
from alerting import HOUR, OK, SERVER, Watched, degraded, low, watched
from collecting import AFTER_THE_WATCH
from database_session import session
from interfering_network import crash, provider_down
from serving import PATIENCE_SECONDS, POLL_SECONDS, eventually, health
from swapping import create

from cambista.api.errors import ErrorCode
from cambista.chains.base import ProviderUnavailableError
from cambista.config import Config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.db.steps import save_step
from cambista.db.swaps import lock_swap
from cambista.domain.flow import give_up_further_refund
from cambista.domain.health import HealthCode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from interfering_network import Interference

pytestmark = pytest.mark.anyio

AN_UNKNOWN_SWAP = "/swaps/00000000-0000-0000-0000-000000000000"
A_REFUSED_ANSWER = "wrong"
WELL_UNDER_RENDERS_LIMIT_SECONDS = 3.5
MOST_REQUESTS_OF_THE_SETUP = int(PATIENCE_SECONDS / POLL_SECONDS)


def unhealthy_says_nothing_healthy(answer: tuple[int, str]) -> None:
    assert answer[0] == 200
    assert "ok" not in answer[1].lower()


def breaking_with(error: Exception) -> Interference:
    async def fail() -> None:
        raise error

    return fail


async def test_a_working_service_with_full_wallets_is_ok(database_url: str) -> None:
    async with watched(database_url) as service:
        assert await service.health() == OK


@pytest.mark.parametrize(
    ("asset", "balance", "expected"),
    [("SOL", "1.25", OK), ("SOL", "1.249999999", low("SOL")), ("ETH", "0.0625", OK), ("ETH", "0.0624", low("ETH"))],
)
async def test_a_payout_wallet_worth_less_than_100_usd_is_low(database_url: str, asset: str, balance: str, expected: tuple[int, str]) -> None:
    async with watched(database_url) as service:
        service.networks[asset].funds = Decimal(balance)

        assert await service.health() == expected


async def test_the_eth_test_wallet_is_checked_and_the_sol_one_is_not(database_url: str) -> None:
    async with watched(database_url) as service:
        service.networks["SOL"].test_funds = Decimal(0)
        assert await service.health() == OK

        service.networks["ETH"].test_funds = Decimal("0.01")
        assert await service.health() == low("ETH test")

        service.networks["ETH"].funds = Decimal(0)
        answer = await service.health()

    assert answer == low("ETH", "ETH test")
    unhealthy_says_nothing_healthy(answer)


async def test_low_wallets_and_errors_are_told_together(database_url: str) -> None:
    async with watched(database_url) as service:
        service.networks["SOL"].funds = Decimal(0)
        await service.client.get(AN_UNKNOWN_SWAP)

        assert await service.health() == (200, "LOW: SOL; DEGRADED: NOT_FOUND")


async def validation(service: Watched) -> None:
    await create(service.client, payout_address="nonsense")


async def bot_check(service: Watched) -> None:
    await create(service.client, turnstile_token=A_REFUSED_ANSWER)


async def not_found(service: Watched) -> None:
    await service.client.get(AN_UNKNOWN_SWAP)


async def provider_is_down(service: Watched) -> None:
    service.lines["SOL"].before["balance"] = provider_down
    await create(service.client)
    service.lines["SOL"].before.clear()


async def no_liquidity(service: Watched) -> None:
    funds = service.networks["SOL"].funds
    service.networks["SOL"].funds = Decimal(0)
    await create(service.client)
    service.networks["SOL"].funds = funds


async def swap_limit(service: Watched) -> None:
    for _ in range(21):
        await create(service.client, amount="0.002")


@pytest.mark.parametrize(
    ("trigger", "problem"),
    [
        (validation, "VALIDATION"),
        (bot_check, "BOT_CHECK"),
        (not_found, "NOT_FOUND"),
        (provider_is_down, "PROVIDER_DOWN SOL"),
        (no_liquidity, "NO_LIQUIDITY SOL"),
        (swap_limit, "SWAP_LIMIT"),
    ],
    ids=["validation", "bot check", "not found", "provider down", "no liquidity", "swap limit"],
)
async def test_an_error_code_is_told_for_an_hour(database_url: str, trigger: Callable[[Watched], Awaitable[None]], problem: str) -> None:
    async with watched(database_url) as service:
        await trigger(service)
        answer = await service.health()
        assert answer == degraded(problem)
        unhealthy_says_nothing_healthy(answer)

        service.clock.advance(HOUR - 1)
        assert await service.health() == degraded(problem)

        service.clock.advance(2)
        assert await service.health() == OK


async def test_a_refused_request_over_the_limit_is_told(database_url: str) -> None:
    saved_once = Config.health_event_resolution_seconds
    server = replace(SERVER, request_limit=MOST_REQUESTS_OF_THE_SETUP, health_event_resolution_seconds=saved_once)

    async with watched(database_url, server) as service:
        await service.client.get(AN_UNKNOWN_SWAP)
        answers = [await service.client.get("/nothing") for _ in range(MOST_REQUESTS_OF_THE_SETUP)]
        assert answers[-1].status_code == 429
        service.clock.advance(SERVER.request_window_seconds + 1)

        assert await service.health() == degraded("NOT_FOUND", "RATE_LIMITED")


class BrokenBotCheck:
    async def passes(self, token: str) -> bool:
        message = f"secret {token}"
        raise RuntimeError(message)


async def test_an_unhandled_exception_of_a_request_is_told_without_its_text(database_url: str) -> None:
    async with watched(database_url, bot_check=BrokenBotCheck()) as service:
        with pytest.raises(RuntimeError):
            await create(service.client)

        assert await service.health() == degraded("UNHANDLED_ERROR")


async def test_the_same_errors_are_told_after_a_restart_and_by_another_copy(database_url: str) -> None:
    async with watched(database_url) as first:
        await not_found(first)

        async with watched(database_url) as second:
            assert await second.health() == degraded("NOT_FOUND")

    async with watched(database_url) as restarted:
        assert await restarted.health() == degraded("NOT_FOUND")


async def test_an_error_is_still_told_when_it_could_not_be_saved(database_url: str) -> None:
    async with watched(database_url) as service:
        await service.execute("ALTER TABLE health_events RENAME TO health_events_elsewhere")
        await not_found(service)
        await service.execute("ALTER TABLE health_events_elsewhere RENAME TO health_events")

        assert await service.health() == degraded("NOT_FOUND")


async def test_a_flood_of_the_same_error_is_saved_once_for_a_while(database_url: str) -> None:
    async with watched(database_url, replace(SERVER, health_event_resolution_seconds=60)) as service:
        await not_found(service)
        await service.execute("DELETE FROM health_events")
        await not_found(service)

        async with watched(database_url) as other:
            assert await other.health() == OK

        service.clock.advance(61)
        await not_found(service)

        async with watched(database_url) as other:
            other.clock.advance(61)
            assert await other.health() == degraded("NOT_FOUND")


async def test_a_swap_that_fails_is_told_for_an_hour(database_url: str) -> None:
    server = replace(SERVER, workers_start_delay_seconds=0, network_loop_seconds=0.02, request_limit=10_000)

    async with watched(database_url, server) as service:
        swap = (await create(service.client)).json()
        service.networks["ETH"].pay(swap["deposit_address"], Decimal("0.00005"))

        async def is_failed() -> bool:
            service.networks["ETH"].mine(6)

            return (await service.client.get(f"/swaps/{swap['id']}")).json()["status"] == "failed"

        await eventually(is_failed)
        assert await service.health() == degraded("SWAP_FAILED")

        service.clock.advance(HOUR + 1)
        assert await service.health() == OK

        await save_a_later_step(database_url, UUID(swap["id"]), service.clock())
        assert await service.health() == OK


async def save_a_later_step(database_url: str, swap_id: UUID, at: datetime) -> None:
    database = Database(replace(SERVER, database_url=database_url), MIGRATIONS_DIRECTORY)
    await database.open()

    try:
        async with database.connection() as connection, connection.transaction():
            await save_step(connection, give_up_further_refund(await lock_swap(connection, swap_id)), at)
    finally:
        await database.close()


async def test_rates_not_refreshed_for_an_hour_are_told(database_url: str) -> None:
    async with watched(database_url) as service:
        service.prices.failure = RuntimeError("Kraken is down")
        await service.execute("UPDATE prices SET updated_at = now() - interval '59 minutes'")
        assert await service.health() == OK

        await service.execute("UPDATE prices SET updated_at = now() - interval '61 minutes'")
        answer = await service.health()
        assert answer == degraded("RATES_STALE")
        unhealthy_says_nothing_healthy(answer)

        await service.execute("UPDATE prices SET updated_at = now()")
        assert await service.health() == degraded("RATES_STALE")

        service.clock.advance(HOUR + 1)
        assert await service.health() == OK


async def test_a_price_source_that_fails_for_a_moment_is_no_error(database_url: str) -> None:
    async with watched(database_url, replace(SERVER, price_refresh_seconds=0.02)) as service:
        service.prices.failure = RuntimeError("Kraken is down")
        calls = service.prices.calls
        await eventually(lambda: asyncio.sleep(0, service.prices.calls > calls + 2))

        assert await service.health() == OK


NEVER = 3600
LOOPING = replace(SERVER, workers_start_delay_seconds=0, network_loop_seconds=0.02, loop_silence_seconds=2, request_limit=10_000)
LOOPING_SLOWLY = replace(LOOPING, loop_silence_seconds=NEVER)


async def is_told(service: Watched, *problems: str) -> None:
    async def check() -> bool:
        return await service.health() == degraded(*problems)

    await eventually(check)


async def test_an_exception_in_a_background_loop_is_told_with_its_network(database_url: str) -> None:
    async with watched(database_url, LOOPING_SLOWLY) as service:
        service.lines["ETH"].before["find_deposits"] = breaking_with(RuntimeError("secret"))

        await is_told(service, "UNHANDLED_ERROR ETH")


async def test_a_collection_step_that_breaks_is_told_with_its_network(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async with watched(database_url, LOOPING_SLOWLY) as service:
        swap = (await create(service.client)).json()
        service.networks["ETH"].pay(swap["deposit_address"], Decimal("0.01"))

        async def is_completed() -> bool:
            for network in service.networks.values():
                network.mine(6)

            return (await service.client.get(f"/swaps/{swap['id']}")).json()["status"] == "completed"

        async def is_watched_to_the_end() -> bool:
            async with session(database_url) as owner:
                return await owner.fetchval("SELECT watch_until IS NOT NULL FROM swaps")

        await eventually(is_completed)
        await eventually(is_watched_to_the_end)
        balance = service.lines["ETH"].balance

        async def broken_at_the_swap(address: str) -> Decimal:
            if address == swap["deposit_address"]:
                message = "secret"
                raise RuntimeError(message)

            return await balance(address)

        monkeypatch.setattr(service.lines["ETH"], "balance", broken_at_the_swap)
        assert await service.health() == OK

        service.clock.advance(AFTER_THE_WATCH)
        await is_told(service, "UNHANDLED_ERROR ETH")


@pytest.mark.parametrize("error", [ProviderUnavailableError("try later"), TimeoutError(), ConnectionError()], ids=["provider", "time", "line"])
async def test_a_network_that_does_not_answer_is_told_once_it_counts_as_down(database_url: str, error: Exception) -> None:
    async with watched(database_url, LOOPING) as service:
        service.lines["ETH"].before["find_deposits"] = breaking_with(error)
        await passes(service, "ETH", 5)
        await asyncio.sleep(LOOPING.loop_silence_seconds * 2)
        assert await service.health() == OK

        service.clock.advance(LOOPING.outage_seconds + 1)
        await is_told(service, "PROVIDER_DOWN ETH")

        service.lines["ETH"].before.clear()
        await passes(service, "ETH", 2)
        service.clock.advance(HOUR + 1)

        assert await service.health() == OK


async def passes(service: Watched, asset: str, count: int) -> None:
    calls = service.lines[asset].calls
    before = calls.count("find_deposits")
    await eventually(lambda: asyncio.sleep(0, calls.count("find_deposits") >= before + count))


async def test_a_loop_whose_database_work_fails_for_long_has_stopped(database_url: str) -> None:
    async with watched(database_url, LOOPING) as service:
        service.lines["ETH"].before["find_deposits"] = breaking_with(OSError("the line to the database broke"))
        await passes(service, "ETH", 3)

        await is_told(service, "LOOP_STOPPED ETH")


async def test_a_network_that_never_passes_its_check_is_down_and_not_a_stopped_loop(database_url: str) -> None:
    async with watched(database_url, replace(LOOPING, outage_seconds=0), unchecked=("SOL",)) as service:
        await asyncio.sleep(LOOPING.loop_silence_seconds * 2)
        service.clock.advance(1)

        await is_told(service, "PROVIDER_DOWN SOL")


async def hang() -> None:
    await asyncio.Event().wait()


async def test_a_loop_that_hangs_has_stopped(database_url: str) -> None:
    async with watched(database_url, replace(LOOPING, network_timeout_seconds=NEVER)) as service:
        service.lines["SOL"].before["find_deposits"] = hang

        await is_told(service, "LOOP_STOPPED SOL")


async def test_a_loop_that_crashed_has_stopped(database_url: str) -> None:
    async with watched(database_url, replace(LOOPING_SLOWLY, loop_restart_delay_seconds=NEVER)) as service:
        service.lines["SOL"].before["find_deposits"] = crash

        await is_told(service, "LOOP_STOPPED SOL")


async def test_loops_that_still_wait_for_their_start_have_not_stopped(database_url: str) -> None:
    server = replace(SERVER, loop_silence_seconds=0.05, network_loop_seconds=0.02)

    async with watched(database_url, server) as service:
        await asyncio.sleep(0.1)

        assert await service.health() == OK


async def test_a_payment_that_the_provider_keeps_putting_off_is_told(database_url: str) -> None:
    server = replace(
        SERVER,
        workers_start_delay_seconds=0,
        network_loop_seconds=0.02,
        request_limit=10_000,
        payment_limits=replace(SERVER.payment_limits, unanswered_seconds=600),
    )

    async with watched(database_url, server) as service:
        service.lines["SOL"].before["sign"] = breaking_with(ProviderUnavailableError("try later"))
        swap = (await create(service.client)).json()
        service.networks["ETH"].pay(swap["deposit_address"], Decimal(swap["deposit_amount"]))
        service.networks["ETH"].mine(6)

        async def is_asked_to_sign_again() -> bool:
            signed = service.lines["SOL"].calls.count("sign")
            await eventually(lambda: asyncio.sleep(0, service.lines["SOL"].calls.count("sign") > signed + 1))

            return True

        await eventually(lambda: asyncio.sleep(0, "sign" in service.lines["SOL"].calls))
        service.clock.advance(599)
        await is_asked_to_sign_again()
        assert await service.health() == OK

        service.clock.advance(2)
        await is_told(service, "PROVIDER_DOWN SOL")


async def test_a_balance_that_cannot_be_read_for_long_is_told(database_url: str) -> None:
    async with watched(database_url) as service:
        assert await service.health() == OK
        service.lines["SOL"].before["balance"] = provider_down
        assert await service.health() == OK

        service.clock.advance(901)
        answer = await service.health()
        assert answer == degraded("BALANCE_UNKNOWN SOL")
        unhealthy_says_nothing_healthy(answer)

        service.lines["SOL"].before.clear()
        service.clock.advance(HOUR + 1)
        assert await service.health() == OK


async def test_health_asks_for_balances_at_most_every_five_minutes(database_url: str) -> None:
    async with watched(database_url, replace(SERVER, health_balance_max_age_seconds=300)) as service:
        service.clock.advance(HOUR)

        for _ in range(5):
            assert await service.health() == OK

        asked = service.lines["ETH"].calls.count("balance")
        service.clock.advance(299)
        assert await service.health() == OK
        assert service.lines["ETH"].calls.count("balance") == asked

        service.clock.advance(2)
        assert await service.health() == OK
        assert service.lines["ETH"].calls.count("balance") == asked + 2


async def test_health_stays_quick_while_a_network_hangs(database_url: str) -> None:
    async with watched(database_url) as service:
        for line in service.lines.values():
            line.before["balance"] = hang

        service.clock.advance(HOUR)
        asked_at = time.monotonic()
        status, _ = await health(service.client)

    assert status == 200
    assert time.monotonic() - asked_at < 2


async def test_health_stays_quick_when_nothing_can_be_saved_about_two_silent_networks(database_url: str) -> None:
    async with watched(database_url) as service:
        for asset in ("ETH", "SOL"):
            service.lines[asset].before["balance"] = provider_down

        await service.health()
        await service.execute("DELETE FROM health_events")
        await service.execute("UPDATE chain_state SET down_since = now() WHERE asset IN ('ETH', 'SOL')")
        service.clock.advance(HOUR + 1)

        async with session(database_url) as other, other.transaction():
            await other.execute("LOCK TABLE health_events IN EXCLUSIVE MODE")
            asked_at = time.monotonic()
            answer = await service.health()
            seconds = time.monotonic() - asked_at

    assert answer == degraded("BALANCE_UNKNOWN ETH", "BALANCE_UNKNOWN SOL", "PROVIDER_DOWN ETH", "PROVIDER_DOWN SOL")
    assert seconds < WELL_UNDER_RENDERS_LIMIT_SECONDS


@pytest.mark.parametrize("word", sorted({*ErrorCode, *HealthCode}))
def test_no_code_contains_the_word_that_means_healthy(word: str) -> None:
    assert "ok" not in word.lower()
