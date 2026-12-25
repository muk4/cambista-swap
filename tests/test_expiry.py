import asyncio
import logging
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import AFTER_THE_WATCH
from interfering_network import InterferingNetwork, meeting, provider_down, two_meeting_networks

from cambista.config import Config

if TYPE_CHECKING:
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

DEADLINE = Config.deposit_window_seconds
WINDOW = Config.watch_window_seconds
OPENING = ["swap_created", "waiting_for_deposit ETH"]
EXPIRED = [*OPENING, "swap_expired"]
LATE_STORY = [
    *EXPIRED,
    "deposit_detected 0.01 ETH",
    "late_deposit",
    "confirmations 0 deposit 6",
    "deposit_confirmed 6 6",
    "refund_sent",
    "confirmations 0 refund 6",
    "refund_confirmed 6 6",
]


async def expired(stage: Stage, copy: Copy) -> dict[str, str]:
    swap = await stage.create()
    stage.clock.advance(DEADLINE)
    await copy.find_deposits()

    return swap


async def shown(stage: Stage, swap: dict[str, str]) -> tuple[object, ...]:
    body = await stage.read(swap)

    return body["status"], body["reason"], body["refund_until"]


async def assert_refunded_late_once(stage: Stage, swap: dict[str, str]) -> None:
    assert (await shown(stage, swap)) == ("refunded", "late_deposit", None)
    assert (stage.refunded(swap), stage.paid_out(swap)) == (["0.0099"], [])
    assert len(await stage.tx_hashes()) == 1
    assert await stage.log(swap) == LATE_STORY


@pytest.mark.parametrize(("waited", "status"), [(DEADLINE - 1, "waiting_deposit"), (DEADLINE, "expired"), (DEADLINE + 1, "expired")])
async def test_a_swap_with_no_deposit_expires_after_2_hours(stage: Stage, waited: float, status: str) -> None:
    swap = await stage.create()
    stage.clock.advance(waited)

    async with stage.copy() as copy:
        await copy.find_deposits()
        await copy.find_deposits()

    assert await stage.status(swap) == status
    assert await stage.log(swap) == (EXPIRED if status == "expired" else OPENING)


async def test_an_expired_swap_says_until_when_a_late_deposit_goes_back(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        assert (await stage.read(swap))["refund_until"] is None

        stage.clock.advance(DEADLINE)
        await copy.find_deposits()

    assert await shown(stage, swap) == ("expired", None, "2026-12-23T20:04:00Z")
    assert await stage.column("SELECT count(*) FROM payments") == [0]


@pytest.mark.parametrize(("waited", "promised"), [(WINDOW, "2026-12-23T20:04:00Z"), (WINDOW + 1, None)])
async def test_the_refund_is_promised_only_while_the_6_hours_last(stage: Stage, waited: float, promised: str | None) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.clock.advance(waited)
        assert await shown(stage, swap) == ("expired", None, promised)

        await copy.find_deposits()

    assert await shown(stage, swap) == ("expired", None, promised)


async def test_an_empty_transfer_does_not_keep_a_swap_open(stage: Stage) -> None:
    swap = await stage.create()
    stage.deposit(swap, "0")
    stage.clock.advance(DEADLINE)

    async with stage.copy() as copy:
        await copy.find_deposits()

    assert await stage.status(swap) == "expired"


async def test_a_deposit_made_on_time_and_seen_a_day_later_is_paid_out(stage: Stage) -> None:
    swap = await stage.create()
    stage.clock.advance(3600)
    stage.deposit(swap)
    stage.clock.advance(86400)

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert stage.paid_out(swap) == ["0.194"]
    assert "swap_expired" not in await stage.log(swap)


async def test_a_deposit_seen_before_the_swap_is_closed_counts_as_made_on_time(stage: Stage) -> None:
    swap = await stage.create()
    stage.clock.advance(86400)
    stage.deposit(swap)

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], [])


async def test_a_deadline_is_compared_with_the_start_of_the_read_and_not_with_the_clock(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    swap = await stage.create()
    stage.clock.advance(DEADLINE - 1)

    async def pay_while_the_answer_is_on_its_way() -> None:
        network.after.clear()
        stage.deposit(swap)
        stage.clock.advance(3600)

    network.after["find_deposits"] = pay_while_the_answer_is_on_its_way

    async with stage.copy(ETH=network) as copy:
        await copy.find_deposits()
        assert await stage.status(swap) == "waiting_deposit"

        await copy.find_deposits()

    assert await stage.status(swap) == "confirming"


async def test_a_swap_is_closed_only_when_the_oldest_answer_came_after_its_deadline(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    swap = await stage.create()
    stage.clock.advance(DEADLINE + 99)

    async with stage.copy(ETH=network) as copy:
        network.age_seconds = 100
        await copy.find_deposits()
        assert await stage.status(swap) == "waiting_deposit"
        assert await stage.column("SELECT read_through FROM chain_state WHERE asset = 'ETH'") == [stage.clock.now - timedelta(seconds=100)]

        network.age_seconds = 99
        await copy.find_deposits()

    assert await stage.status(swap) == "expired"


async def test_a_swap_is_not_closed_while_its_network_cannot_be_read(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    swap = await stage.create()
    stage.clock.advance(86400)

    network.before["find_deposits"] = provider_down

    async with stage.copy(ETH=network) as copy:
        with pytest.raises(ConnectionError):
            await copy.find_deposits()

        await copy.find_deposits("SOL")
        assert await stage.status(swap) == "waiting_deposit"

        network.before.clear()
        await copy.find_deposits()

    assert await stage.status(swap) == "expired"


async def test_a_swap_with_a_deposit_noted_by_an_older_version_does_not_expire(stage: Stage) -> None:
    swap = await stage.create()
    tx_hash = stage.deposit(swap, "0.5")

    await stage.note_deposit_as_an_older_copy(swap, tx_hash, "0.5", is_main=True)
    stage.clock.advance(86400)

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert (await stage.status(swap), stage.refunded(swap)) == ("refunded", ["0.4999"])
    assert "swap_expired" not in await stage.log(swap)


@pytest.mark.parametrize("table", ["swaps", "events", "chain_state"])
async def test_a_crash_while_a_swap_is_being_closed_leaves_nothing_half_done(stage: Stage, table: str) -> None:
    swap = await stage.create()
    stage.clock.advance(DEADLINE)

    async with stage.copy() as copy:
        await stage.assert_a_read_crashes_on(copy, table)

        assert (await stage.status(swap), await stage.log(swap)) == ("waiting_deposit", OPENING)

        await copy.find_deposits()

    assert (await stage.status(swap), await stage.log(swap)) == ("expired", EXPIRED)


async def test_two_copies_closing_the_same_swap_close_it_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    networks = [InterferingNetwork(stage.networks["ETH"]) for _ in range(2)]
    networks[0].after["find_deposits"] = networks[1].after["find_deposits"] = meeting(2)
    swap = await stage.create()
    stage.clock.advance(DEADLINE)

    async with stage.copy(ETH=networks[0]) as old, stage.copy(ETH=networks[1]) as new:
        await asyncio.gather(old.find_deposits(), new.find_deposits())

    assert await stage.log(swap) == EXPIRED
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


@pytest.mark.parametrize("amount", ["0.01", "0.0102", "0.5"])
async def test_a_deposit_after_expiry_is_refunded_whatever_its_amount(stage: Stage, amount: str) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.clock.advance(60)
        stage.deposit(swap, amount)
        await copy.find_deposits()
        assert await shown(stage, swap) == ("refunding", "late_deposit", None)
        assert (await stage.read(swap))["refund"] == {"received_amount": amount, "sent_amount": None}

        await stage.finish(copy)

    assert (await stage.status(swap), stage.paid_out(swap)) == ("refunded", [])
    assert stage.refunded(swap) == [str(Decimal(amount) - Decimal("0.0001"))]


async def test_a_late_refund_tells_its_story(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.deposit(swap)
        await stage.finish(copy)

    await assert_refunded_late_once(stage, swap)


async def test_a_late_deposit_the_fee_takes_whole_fails_the_swap(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.deposit(swap, "0.0001")
        await stage.finish(copy)

    assert (await shown(stage, swap))[:2] == ("failed", "below_fee")
    assert (stage.refunded(swap), await stage.tx_hashes()) == ([], [])


@pytest.mark.parametrize("waited", [0, 3600, WINDOW - 1, WINDOW])
async def test_an_expired_swap_is_watched_for_6_more_hours(stage: Stage, waited: float) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.clock.advance(waited)
        await copy.find_deposits()
        stage.deposit(swap)
        await copy.find_deposits()

    assert await stage.status(swap) == "refunding"


async def test_a_deposit_after_the_6_hours_is_left_alone(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.clock.advance(AFTER_THE_WATCH)
        await copy.find_deposits()
        stage.deposit(swap)
        await stage.finish(copy)

    assert (await stage.status(swap), await stage.column("SELECT count(*) FROM deposits")) == ("expired", [0])


async def test_a_late_deposit_seen_after_a_long_break_still_goes_back(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.clock.advance(3600)
        stage.deposit(swap)
        stage.clock.advance(86400)
        await stage.finish(copy)

    await assert_refunded_late_once(stage, swap)


async def test_a_day_of_downtime_starts_the_6_hours_when_the_swap_is_closed(stage: Stage) -> None:
    swap = await stage.create()
    stage.clock.advance(86400)

    async with stage.copy() as copy:
        await copy.find_deposits()
        assert (await stage.read(swap))["refund_until"] == "2026-12-24T18:04:00Z"

        stage.clock.advance(WINDOW)
        stage.deposit(swap)
        await stage.finish(copy)

    await assert_refunded_late_once(stage, swap)


@pytest.mark.parametrize("table", ["chain_state", "deposits", "swaps", "events", "payments", "payment_txs"])
async def test_a_crash_while_saving_a_late_refund_loses_and_doubles_nothing(stage: Stage, table: str) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.deposit(swap)
        await stage.work_through_crashes(copy, table)

    await assert_refunded_late_once(stage, swap)


async def test_a_crash_around_any_network_call_never_refunds_a_late_deposit_twice(stage: Stage, crashing_network: InterferingNetwork) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)

    stage.deposit(swap)
    await stage.crash_and_restart(crashing_network)

    await assert_refunded_late_once(stage, swap)


async def test_two_copies_refund_a_late_deposit_once(stage: Stage) -> None:
    networks = two_meeting_networks(stage.networks["ETH"])

    async with stage.copy() as copy:
        swap = await expired(stage, copy)

    stage.deposit(swap)
    await stage.work_in_two_copies(networks)

    await assert_refunded_late_once(stage, swap)


async def test_the_6_hours_start_again_once_a_late_deposit_is_refunded(stage: Stage) -> None:
    async with stage.copy() as copy:
        swap = await expired(stage, copy)
        stage.clock.advance(WINDOW - 3600)
        stage.deposit(swap)
        await stage.finish(copy)
        stage.clock.advance(WINDOW - 1)
        await copy.find_deposits()
        stage.deposit(swap, "0.3")
        await stage.finish(copy)

    assert await stage.status(swap) == "refunded"
    assert stage.refunded(swap) == ["0.0099", "0.2999"]


@pytest.mark.parametrize(
    ("waited", "end", "refunded", "paid_out"),
    [(0, "completed", ["0.2999"], ["0.194"]), (DEADLINE, "refunded", ["0.0099", "0.2999"], [])],
    ids=["on time", "late"],
)
async def test_two_deposits_found_by_one_read_are_told_apart(stage: Stage, waited: float, end: str, refunded: list[str], paid_out: list[str]) -> None:
    async with stage.copy() as copy:
        swap = await stage.create()
        stage.clock.advance(waited)
        await copy.find_deposits()
        stage.deposit(swap)
        stage.deposit(swap, "0.3")
        await stage.finish(copy, passes=6)

    assert (await stage.status(swap), stage.refunded(swap), stage.paid_out(swap)) == (end, refunded, paid_out)
    assert await stage.column("SELECT is_main FROM deposits ORDER BY id") == [True, False]
