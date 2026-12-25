import asyncio
import contextlib
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

import pytest
from aiohttp import web
from serving import eventually
from swapping import BTC_TO_ETH, create
from test_bitcoin_watching import HOUR, PASS_SECONDS, StageTicks, listening_to, pays, watching

from cambista.chains.base import Deposit, ProviderUnavailableError
from cambista.config import BITCOIN, DEPOSIT_LIMITS, BitcoinConfig, Config
from cambista.db.unread_addresses import forget_unread, mark_unread, read_unread

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping, Sequence

    from stage import Copy, Stage
    from test_bitcoin_watching import Watch

    from cambista.chains.base import Reading

pytestmark = pytest.mark.anyio

DEPOSIT = 30_000
DEADLINE = Config.deposit_window_seconds
WATCH_IS_OVER = Config.watch_window_seconds + DEPOSIT_LIMITS.watch_margin_seconds
ONE_ROUND = 1800
READS_OF_A_MINUTE = replace(BITCOIN, reads_at_once=60 // PASS_SECONDS * BITCOIN.reads_at_once)
SETTLED = BITCOIN.patience_seconds + 2 * BITCOIN.reread_seconds
REFUSALS: dict[str, Callable[[], web.Response]] = {
    "refused": lambda: web.Response(status=400, text="Too many history entries"),
    "too long": lambda: web.Response(text=" " * (BITCOIN.most_answer_bytes + 1)),
    "broken": lambda: web.Response(status=503),
    "a page": lambda: web.Response(text="<html>"),
}
UNREAD = "SELECT count(unread_since) FROM swaps"


def refuse(watch: Watch, *addresses: str, how: str = "refused") -> None:
    watch.provider.failure = lambda path: REFUSALS[how]() if path.startswith("address/") and path.split("/")[1] in addresses else None


def silence(watch: Watch, *, how: str = "broken", about: str = "address/") -> None:
    watch.provider.failure = lambda path: REFUSALS[how]() if path.startswith(about) else None


async def looks(watch: Watch, addresses: Sequence[str], seconds: float) -> list[Reading]:
    return [await watch.look(addresses) for _ in range(int(seconds / PASS_SECONDS))]


@pytest.mark.parametrize("how", REFUSALS)
@pytest.mark.parametrize("count", [1, 6])
async def test_an_address_that_cannot_be_read_holds_back_no_other_one(how: str, count: int) -> None:
    async with watching() as watch:
        [unreadable, *others] = watch.addresses(count)
        refuse(watch, unreadable, how=how)
        first = await looks(watch, [unreadable, *others], SETTLED)
        assert not any(reading.is_complete for reading in first[: int(BITCOIN.patience_seconds / PASS_SECONDS)])

        watch.provider.asked.clear()
        readings = await looks(watch, [unreadable, *others], HOUR)

        assert all({*reading.unread} == {unreadable} for reading in readings)
        assert all(reading.is_complete for reading in readings)
        assert max(reading.age_seconds for reading in readings) <= BITCOIN.reread_seconds + count * PASS_SECONDS
        assert watch.provider.asked["address"] <= (count + 1) * (HOUR / BITCOIN.reread_seconds + 1)


async def test_an_address_that_never_answers_in_time_holds_back_no_other_one() -> None:
    async with watching(replace(BITCOIN, call_seconds=0.1)) as watch:
        addresses = watch.addresses(3)

        async def never_about_the_first(path: str) -> None:
            if addresses[0] in path.split("/"):
                await asyncio.sleep(1)

        watch.provider.before = never_about_the_first
        await looks(watch, addresses, SETTLED)
        readings = await looks(watch, addresses, HOUR / 2)

        assert all({*reading.unread} == {addresses[0]} for reading in readings)
        assert all(reading.is_complete for reading in readings)
        assert max(reading.age_seconds for reading in readings) <= BITCOIN.reread_seconds + 3 * PASS_SECONDS


async def test_an_address_that_can_be_read_again_is_followed_like_any_other() -> None:
    async with watching() as watch:
        addresses = watch.addresses(3)
        refuse(watch, addresses[0])
        watch.show(pays(addresses[0], satoshi=DEPOSIT))
        assert {*(await looks(watch, addresses, SETTLED))[-1].unread} == {addresses[0]}

        watch.provider.failure = None
        readings = await looks(watch, addresses, BITCOIN.reread_seconds + PASS_SECONDS)

        assert not readings[-1].unread
        assert [deposit for reading in readings for deposit in reading.deposits] == [Deposit(addresses[0], "b" * 64, Decimal("0.0003"))]


async def test_an_outage_of_the_provider_makes_no_address_unreadable() -> None:
    async with watching() as watch:
        addresses = watch.addresses(5)
        await watch.look(addresses)
        watch.provider.failure = lambda _path: web.Response(status=503)

        for _ in range(HOUR // PASS_SECONDS):
            with contextlib.suppress(ProviderUnavailableError):
                assert not (await watch.look(addresses)).unread

            watch.ticks.now += PASS_SECONDS

        watch.provider.failure = None
        watch.ticks.now += BITCOIN.longest_pause_seconds
        readings = await looks(watch, addresses, 60)
        assert not any(reading.unread for reading in readings)
        assert readings[-1].is_complete


async def reads_again(watch: Watch, addresses: Sequence[str], seconds: float) -> bool:
    for _ in range(int(seconds / PASS_SECONDS)):
        try:
            reading = await watch.look(addresses)
        except ProviderUnavailableError:
            watch.ticks.now += PASS_SECONDS
        else:
            if reading.is_complete:
                return True

    return False


@pytest.mark.parametrize("how", REFUSALS)
async def test_an_outage_ends_also_when_only_the_unused_address_is_not_answered(how: str) -> None:
    async with watching() as watch:
        addresses = watch.addresses(3)
        silence(watch)
        assert not await reads_again(watch, addresses, SETTLED)

        watch.provider.failure = lambda path: REFUSALS[how]() if path.startswith("address/") and path.split("/")[1] not in addresses else None
        assert await reads_again(watch, addresses, SETTLED)


async def test_a_provider_with_time_for_one_answer_a_pass_still_tells_about_every_address_that_is_due() -> None:
    async with watching(replace(BITCOIN, call_seconds=0.4)) as watch:
        addresses = watch.addresses(4)
        watch.show(*(pays(address, f"{place + 1:064x}", DEPOSIT) for place, address in enumerate(addresses)))

        async def slowly(path: str) -> None:
            if path.startswith("address/"):
                await asyncio.sleep(0.25)

        watch.provider.before = slowly
        told: set[str] = set()

        for _ in range(3 * len(addresses)):
            told |= {deposit.address for deposit in (await watch.look(addresses)).deposits}
            watch.ticks.now += BITCOIN.reread_seconds

        assert told == {*addresses}


async def test_an_address_is_unread_as_of_the_last_try_that_failed() -> None:
    async with watching() as watch:
        addresses = watch.addresses(2)
        refuse(watch, addresses[0], how="broken")
        readings = await looks(watch, addresses, SETTLED + HOUR)
        ages = [reading.unread[addresses[0]] for reading in readings if reading.unread]

        assert min(ages) <= PASS_SECONDS
        assert BITCOIN.reread_seconds <= max(ages) <= BITCOIN.reread_seconds + 2 * PASS_SECONDS


async def test_an_address_has_to_fail_again_after_an_outage() -> None:
    async with watching() as watch:
        addresses = watch.addresses(2)
        refuse(watch, addresses[0], how="broken")
        assert (await looks(watch, addresses, SETTLED))[-1].unread
        silence(watch, about="")

        for _ in range(HOUR // PASS_SECONDS):
            with contextlib.suppress(ProviderUnavailableError):
                await watch.look(addresses)

            watch.ticks.now += PASS_SECONDS

        refuse(watch, addresses[0], how="broken")
        watch.ticks.now += BITCOIN.longest_pause_seconds
        assert not any(reading.unread for reading in await looks(watch, addresses, BITCOIN.patience_seconds))
        assert (await looks(watch, addresses, SETTLED))[-1].unread


@asynccontextmanager
async def bitcoin_copy(
    stage: Stage, confirm_seconds: float = DEPOSIT_LIMITS.confirm_seconds, network: BitcoinConfig = BITCOIN
) -> AsyncGenerator[tuple[Watch, Copy]]:
    settings = replace(stage.config, deposit_limits=replace(DEPOSIT_LIMITS, confirm_seconds=confirm_seconds))

    async with watching(network, StageTicks(stage)) as watch, stage.copy(settings, BTC=watch.network) as copy:
        yield watch, copy


async def pass_time(stage: Stage, copy: Copy, seconds: float, step: float = 60) -> None:
    for _ in range(int(seconds / step)):
        stage.clock.advance(step)
        await copy.find_deposits("BTC")


async def pass_outage(stage: Stage, copy: Copy, seconds: float) -> None:
    for _ in range(int(seconds / 60)):
        with contextlib.suppress(ProviderUnavailableError, TimeoutError):
            await pass_time(stage, copy, 60)


async def statuses(stage: Stage, *swaps: Mapping[str, str]) -> list[object]:
    return [await stage.status(swap) for swap in swaps]


async def test_a_swap_with_an_unreadable_address_stops_no_other_one_and_gives_its_place_back(stage: Stage) -> None:
    async with bitcoin_copy(stage, network=READS_OF_A_MINUTE) as (watch, copy):
        swaps = [await stage.create(**BTC_TO_ETH) for _ in range(stage.config.offer.active_swaps)]
        refuse(watch, swaps[0]["deposit_address"])
        assert (await create(stage.client, **BTC_TO_ETH)).status_code == 503
        await pass_time(stage, copy, DEADLINE + ONE_ROUND)

        assert await statuses(stage, *swaps) == ["waiting_deposit", *["expired"] * (len(swaps) - 1)]
        assert "PROVIDER_DOWN BTC" in (await stage.client.get("/health")).text

        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_seconds - DEADLINE - ONE_ROUND)
        assert await stage.status(swaps[0]) == "waiting_deposit"
        await pass_time(stage, copy, HOUR)

        assert await stage.status(swaps[0]) == "failed"
        assert (await stage.log(swaps[0]))[-1] == "error 6 no_confirmations"
        assert "SWAP_FAILED" in (await stage.client.get("/health")).text
        assert (await create(stage.client, **BTC_TO_ETH)).status_code == 201


async def test_a_short_silence_about_one_address_raises_no_alarm(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        swaps = [await stage.create(**BTC_TO_ETH) for _ in range(2)]
        refuse(watch, swaps[0]["deposit_address"])
        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_alarm_seconds - 60)
        assert await stage.column(UNREAD) == [1]
        watch.provider.failure = None
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds)

        assert await stage.column(UNREAD) == [0]
        assert "PROVIDER_DOWN" not in (await stage.client.get("/health")).text


async def test_a_deposit_made_on_time_is_paid_out_once_its_address_is_read_again(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        [paid, unpaid] = [await stage.create(**BTC_TO_ETH) for _ in range(2)]
        await pass_time(stage, copy, 120)
        refuse(watch, paid["deposit_address"])
        watch.show(pays(paid["deposit_address"], satoshi=DEPOSIT, is_confirmed=True))
        await pass_time(stage, copy, DEADLINE + HOUR)
        assert await statuses(stage, paid, unpaid) == ["waiting_deposit", "expired"]

        watch.provider.failure = None
        await pass_time(stage, copy, BITCOIN.reread_seconds + 60)

        assert await statuses(stage, paid, unpaid) == ["paying_out", "expired"]


async def test_a_new_copy_does_not_forget_since_when_an_address_is_unreadable(stage: Stage) -> None:
    swap = await stage.create(**BTC_TO_ETH)

    for _ in range(int(DEPOSIT_LIMITS.unread_seconds) // HOUR + 1):
        assert await stage.status(swap) == "waiting_deposit"

        async with bitcoin_copy(stage) as (watch, copy):
            refuse(watch, swap["deposit_address"])
            await pass_time(stage, copy, HOUR)

    assert await stage.status(swap) == "failed"


async def down(stage: Stage) -> list[object]:
    return await stage.column("SELECT asset FROM chain_state WHERE down_since IS NOT NULL")


@pytest.mark.parametrize("how", REFUSALS)
@pytest.mark.parametrize("count", [1, 3])
async def test_the_newest_block_alone_does_not_make_an_address_unreadable(stage: Stage, how: str, count: int) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        swaps = [await stage.create(**BTC_TO_ETH) for _ in range(count)]
        await pass_time(stage, copy, 120, step=PASS_SECONDS)
        watch.show(*(pays(swap["deposit_address"], digit * 64, DEPOSIT, is_confirmed=True) for swap, digit in zip(swaps, "123", strict=False)))
        silence(watch, how=how)
        await pass_outage(stage, copy, DEPOSIT_LIMITS.unread_seconds + HOUR)

        assert await stage.column(UNREAD) == [0]
        assert await down(stage) == ["BTC"]
        refused = await create(stage.client, **BTC_TO_ETH)
        assert (refused.status_code, refused.json()["code"]) == (503, "PROVIDER_DOWN")
        assert await statuses(stage, *swaps) == ["waiting_deposit"] * count

        watch.provider.failure = None
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds, step=PASS_SECONDS)
        assert await statuses(stage, *swaps) == ["paying_out"] * count
        assert await down(stage) == []


async def test_a_new_copy_does_not_end_an_outage_by_the_newest_block_alone(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        await stage.create(**BTC_TO_ETH)
        silence(watch)
        await pass_outage(stage, copy, 600)
        assert await down(stage) == ["BTC"]

    async with bitcoin_copy(stage) as (watch, copy):
        silence(watch)

        for _ in range(60):
            stage.clock.advance(PASS_SECONDS)

            with contextlib.suppress(ProviderUnavailableError):
                await copy.find_deposits("BTC")

            assert await down(stage) == ["BTC"]


@pytest.mark.parametrize("trouble", ["the provider", "the addresses", "the server"])
async def test_the_time_of_an_outage_does_not_count_against_an_unreadable_address(stage: Stage, trouble: str) -> None:
    swaps = [await stage.create(**BTC_TO_ETH) for _ in range(2)]
    [address, _] = [swap["deposit_address"] for swap in swaps]

    async with bitcoin_copy(stage) as (watch, copy):
        refuse(watch, address, how="broken")
        await pass_time(stage, copy, 600)
        assert await stage.column(UNREAD) == [1]

        if trouble != "the server":
            silence(watch, about="" if trouble == "the provider" else "address/")
            await pass_outage(stage, copy, DEPOSIT_LIMITS.unread_seconds + HOUR)

    if trouble == "the server":
        stage.clock.advance(DEPOSIT_LIMITS.unread_seconds + HOUR)

    async with bitcoin_copy(stage) as (watch, copy):
        refuse(watch, address, how="broken")
        watch.show(pays(address, satoshi=DEPOSIT, is_confirmed=True))
        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_seconds - HOUR)
        assert await statuses(stage, *swaps) == ["waiting_deposit", "expired"]

        watch.provider.failure = None
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds)
        assert await stage.status(swaps[0]) == "paying_out"


async def test_the_copy_that_saw_an_outage_starts_anew_with_an_unreadable_address(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        [paid, _] = [await stage.create(**BTC_TO_ETH) for _ in range(2)]
        watch.show(pays(paid["deposit_address"], satoshi=DEPOSIT, is_confirmed=True))
        refuse(watch, paid["deposit_address"], how="broken")
        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_seconds)
        assert await stage.status(paid) == "waiting_deposit"
        silence(watch, about="")
        await pass_outage(stage, copy, DEPOSIT_LIMITS.unread_seconds)
        watch.provider.failure = None
        stage.clock.advance(BITCOIN.longest_pause_seconds)
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds, step=PASS_SECONDS)

        assert await stage.status(paid) == "paying_out"


async def test_an_address_that_stays_unreadable_after_an_outage_uses_up_the_rest_of_its_time(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        [unreadable, _] = [await stage.create(**BTC_TO_ETH) for _ in range(2)]
        refuse(watch, unreadable["deposit_address"])
        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_seconds - 2 * HOUR)
        silence(watch, about="")
        await pass_outage(stage, copy, DEPOSIT_LIMITS.unread_seconds)
        refuse(watch, unreadable["deposit_address"])
        await pass_time(stage, copy, HOUR)
        assert await stage.status(unreadable) == "waiting_deposit"
        await pass_time(stage, copy, 2 * HOUR)

        assert await stage.status(unreadable) == "failed"


async def test_an_older_read_does_not_clear_an_address_that_failed_later(stage: Stage) -> None:
    swap = await stage.create(**BTC_TO_ETH)
    failed_at = stage.clock.now
    ids = [UUID(swap["id"])]

    async with stage.pooled_session() as connection:
        await connection.execute("UPDATE chain_state SET read_through = $1", failed_at - timedelta(hours=1))
        await mark_unread(connection, dict.fromkeys(ids, failed_at), DEPOSIT_LIMITS.longest_unread_break)
        await forget_unread(connection, ids, failed_at - timedelta(seconds=1))
        assert await read_unread(connection, ids) == dict.fromkeys(ids, timedelta())
        await forget_unread(connection, ids, failed_at)
        assert await read_unread(connection, ids) == {}


async def test_two_copies_that_disagree_about_an_address_raise_no_alarm(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    async with bitcoin_copy(stage) as (one, first), bitcoin_copy(stage) as (_, second):
        swaps = [await stage.create(**BTC_TO_ETH) for _ in range(3)]
        refuse(one, swaps[0]["deposit_address"])

        for _ in range(int(DEPOSIT_LIMITS.unread_seconds + HOUR) // 60):
            await pass_time(stage, first, 60)
            await second.find_deposits("BTC")

        assert await statuses(stage, *swaps) == ["expired"] * 3
        assert "nobody knows whether it was paid" not in caplog.text
        assert "PROVIDER_DOWN" not in (await stage.client.get("/health")).text


async def completed(stage: Stage, watch: Watch, copy: Copy, count: int) -> list[dict[str, str]]:
    swaps = [await stage.create(**BTC_TO_ETH) for _ in range(count)]
    watch.show(*(pays(swap["deposit_address"], digit * 64, DEPOSIT, is_confirmed=True) for swap, digit in zip(swaps, "123", strict=False)))
    await pass_time(stage, copy, 300)

    for _ in range(2 * count):
        await copy.pay_out("ETH")
        stage.networks["ETH"].mine(6)

    assert await statuses(stage, *swaps) == ["completed"] * count

    return swaps


async def collected(stage: Stage) -> list[object]:
    return await stage.column("SELECT swap_id::text FROM collections")


async def test_the_watch_of_an_unreadable_address_does_not_end_and_nothing_is_collected_from_it(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        [unreadable, other] = await completed(stage, watch, copy, 2)
        seen = watch.provider.view().seen
        await pass_time(stage, copy, Config.watch_window_seconds - HOUR)
        refuse(watch, unreadable["deposit_address"])
        watch.show(*seen, pays(unreadable["deposit_address"], "e" * 64, 50_000, is_confirmed=True))
        await pass_time(stage, copy, 2 * HOUR)

        assert await collected(stage) == [other["id"]]

        watch.provider.failure = None
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds)

        assert await stage.column("SELECT kind || ' ' || amount::float FROM payments WHERE kind = 'refund'") == ["refund 0.0005"]
        assert await collected(stage) == [other["id"]]


async def test_an_unreadable_address_of_a_finished_swap_is_left_to_the_owner(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        [swap] = await completed(stage, watch, copy, 1)
        refuse(watch, swap["deposit_address"])
        await pass_time(stage, copy, WATCH_IS_OVER + HOUR)
        watch.provider.asked.clear()
        await pass_time(stage, copy, HOUR)

        assert watch.provider.asked["address"] == 0
        assert await collected(stage) == []
        assert await stage.column(UNREAD) == [1]


async def test_a_swap_whose_deposit_vanished_waits_for_a_look_at_its_address(stage: Stage) -> None:
    async with bitcoin_copy(stage, HOUR) as (watch, copy):
        swap = await stage.create(**BTC_TO_ETH)
        address = swap["deposit_address"]
        watch.show(pays(address, "1" * 64, DEPOSIT))
        await copy.find_deposits("BTC")
        assert await stage.status(swap) == "confirming"

        refuse(watch, address)
        watch.show(pays(address, "2" * 64, DEPOSIT, is_confirmed=True))
        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_seconds)
        assert await stage.status(swap) == "confirming"

        watch.provider.failure = None
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds)
        assert await stage.status(swap) == "paying_out"


async def test_a_swap_whose_deposit_vanished_fails_when_its_address_stays_unreadable(stage: Stage) -> None:
    async with bitcoin_copy(stage, HOUR) as (watch, copy):
        swap = await stage.create(**BTC_TO_ETH)
        watch.show(pays(swap["deposit_address"], "1" * 64, DEPOSIT))
        await copy.find_deposits("BTC")
        refuse(watch, swap["deposit_address"])
        watch.show()
        await pass_time(stage, copy, DEPOSIT_LIMITS.unread_seconds + HOUR)

        assert await stage.status(swap) == "failed"


async def test_a_read_that_was_cut_off_tells_its_deposits_with_the_next_one(stage: Stage) -> None:
    quick = replace(stage.config, network_timeout_seconds=0.3)

    async with watching(ticks=StageTicks(stage)) as watch, stage.copy(quick, BTC=watch.network) as copy:
        swaps = [await stage.create(**BTC_TO_ETH) for _ in range(2)]
        await pass_time(stage, copy, 15, step=PASS_SECONDS)
        stage.clock.advance(DEADLINE - 60)
        await copy.find_deposits("BTC")
        watch.show(*(pays(swap["deposit_address"], digit * 64, DEPOSIT, is_confirmed=True) for swap, digit in zip(swaps, "12", strict=True)))
        stage.clock.advance(BITCOIN.reread_seconds)
        answers = [1, 0]

        async def second_never_comes(path: str) -> None:
            if path.startswith("address") and answers.pop() == 1:
                await asyncio.sleep(1)

        watch.provider.before = second_never_comes

        with pytest.raises(TimeoutError):
            await copy.find_deposits("BTC")

        watch.provider.before = None
        await pass_time(stage, copy, 15, step=PASS_SECONDS)

        assert await statuses(stage, *swaps) == ["paying_out"] * 2


async def test_a_deposit_made_while_its_address_is_being_read_is_not_late(stage: Stage) -> None:
    async with bitcoin_copy(stage) as (watch, copy):
        swap = await stage.create(**BTC_TO_ETH)
        await copy.find_deposits("BTC")
        stage.clock.advance(DEADLINE - 1)

        async def paid_while_the_answer_travels(path: str) -> None:
            if path.startswith("address"):
                stage.clock.advance(3)

        watch.provider.before = paid_while_the_answer_travels
        await copy.find_deposits("BTC")
        watch.provider.before = None
        assert await stage.status(swap) == "waiting_deposit"

        watch.show(pays(swap["deposit_address"], satoshi=DEPOSIT, is_confirmed=True))
        await pass_time(stage, copy, 2 * BITCOIN.reread_seconds)
        assert await stage.status(swap) == "paying_out"


async def test_the_state_of_a_deposit_is_taken_from_a_read_only_while_it_is_fresh() -> None:
    async with watching() as watch:
        [address] = watch.addresses(1)
        deposit = Deposit(address, "b" * 64, Decimal("0.0003"))
        watch.show(pays(address, satoshi=DEPOSIT, is_confirmed=True))
        await watch.look([address])
        watch.show()

        assert (await watch.network.deposit_state(deposit)).kind == "confirmed"
        watch.ticks.now += BITCOIN.kept_seconds
        assert (await watch.network.deposit_state(deposit)).kind == "unknown"


async def test_news_that_comes_during_a_read_makes_the_address_read_again() -> None:
    async with watching(replace(BITCOIN, listen_seconds=0.01)) as watch:
        [address] = watch.addresses(1)
        await watch.look([address])
        await eventually(lambda: listening_to(watch, [address]))
        watch.ticks.now += BITCOIN.reread_seconds

        async def told_during_the_read(path: str) -> None:
            if path.startswith("address"):
                watch.ticks.now += 1
                await watch.provider.tell([address])
                await asyncio.sleep(0.1)

        watch.provider.before = told_during_the_read
        await watch.look([address])
        watch.provider.before = None
        watch.show(pays(address, satoshi=DEPOSIT))

        assert [deposit.address for deposit in (await watch.look([address])).deposits] == [address]


async def test_a_first_read_without_the_newest_block_is_no_answer() -> None:
    async with watching() as watch:
        watch.provider.failure = lambda _path: web.Response(status=503)

        with pytest.raises(ProviderUnavailableError, match="No Bitcoin address was read"):
            await watch.look(watch.addresses(1))
