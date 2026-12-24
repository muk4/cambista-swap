import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import COLLECTIONS, DAY, WATCH, collected, collection_sent, end_the_watch, watched_to_the_end
from database_session import session
from deposit_steps import finished
from failing_payments import HOUR, MINUTE, OTHER_ETH, TO_OTHER_ETH, force, let_time_pass
from interfering_network import CRASH_POINTS, Crash, InterferingNetwork, crash, provider_down, two_meeting_networks
from vanishing_deposits import PAYMENTS, detected

from cambista.chains.base import TxKind
from cambista.chains.memory import MemoryNetwork
from cambista.config import COLLECTION_LIMITS, DEPOSIT_LIMITS, Config
from cambista.db.commitments import read_commitments
from cambista.db.payments import read_payments_from
from cambista.domain.funds import Wallet

if TYPE_CHECKING:
    from stage import Copy, Stage

    from cambista.chains.base import ChainAdapter

pytestmark = pytest.mark.anyio

FEE = Decimal("0.0001")
WHOLE = Decimal("0.01") - FEE
RARELY_ASKED = Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, counted_silence_seconds=DAY))
RETRIES = (MINUTE, 10 * MINUTE, HOUR)
WHILE_LOST = DAY + 2 * HOUR


def signed_collections(stage: Stage, eth: InterferingNetwork) -> int:
    return eth.receivers.count(stage.networks["ETH"].payout_address())


async def shown_to_the_user(stage: Stage, swap: dict[str, str]) -> tuple[object, ...]:
    return {**await stage.read(swap), "seconds_left": None}, await stage.log(swap)


async def lose_a_further_deposit(stage: Stage, copy: Copy, amount: str = "0.3") -> tuple[dict[str, str], str]:
    swap = await finished(stage, copy)
    lost = await detected(stage, copy, swap, amount)
    stage.networks["ETH"].forget(lost)

    return swap, lost


async def return_deposits_up_to_the_limit(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await copy.find_deposits()

    for _ in range(DEPOSIT_LIMITS.further_deposits):
        stage.deposit(swap, "0.3")

    await stage.finish(copy, passes=2 * DEPOSIT_LIMITS.further_deposits)
    assert stage.refunded(swap) == ["0.2999"] * DEPOSIT_LIMITS.further_deposits


def bring_back(stage: Stage, lost: str) -> None:
    stage.networks["ETH"].bring_back(lost)
    stage.networks["ETH"].mine(6)
    stage.clock.advance(HOUR)


async def assert_returned_and_collected(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await stage.finish(copy, passes=6)
    assert (stage.refunded(swap), collected(stage)) == (["0.2999"], [WHOLE])


async def assert_collected_once(stage: Stage, copy: Copy) -> None:
    await stage.finish(copy)
    assert (await stage.column(COLLECTIONS), collected(stage)) == (["confirmed"], [WHOLE])


async def wait_until_given_up(stage: Stage, network: ChainAdapter | None = None) -> None:
    async with stage.copy(RARELY_ASKED, ETH=network or stage.networks["ETH"]) as copy:
        for _ in range(WHILE_LOST // HOUR):
            stage.clock.advance(HOUR)
            await copy.find_deposits()

            if await stage.column(COLLECTIONS):
                return


async def queue_a_collection_and_then_a_payout(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await watched_to_the_end(stage, copy)
    await stage.queue_payout(copy, **TO_OTHER_ETH)
    eth.receivers.clear()


async def use_up_the_retries(stage: Stage, copy: Copy) -> None:
    await copy.pay_out("ETH")

    for wait in RETRIES:
        stage.clock.advance(wait)
        await copy.pay_out("ETH")


def test_the_limits_come_from_the_configuration() -> None:
    config = Config(database_url="")
    assert (config.collection_limits, config.watch_window_seconds) == (COLLECTION_LIMITS, WATCH)


async def test_the_whole_balance_is_collected_once_after_six_hours_and_the_page_shows_nothing_of_it(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    shown = await shown_to_the_user(stage, swap)
    stage.networks["ETH"].pay(swap["deposit_address"], Decimal(0))
    await copy.find_deposits()
    stage.clock.advance(WATCH)
    await stage.finish(copy)
    assert await stage.column(COLLECTIONS) == []

    stage.clock.advance(1)
    await assert_collected_once(stage, copy)
    assert stage.networks["ETH"].held(swap["deposit_address"]) == 0
    assert await shown_to_the_user(stage, swap) == shown

    stage.deposit(swap, "0.002")
    stage.networks["ETH"].mine(6)
    stage.clock.advance(3 * DAY)
    await assert_collected_once(stage, copy)


@pytest.mark.parametrize("status", ["refunded", "expired", "failed", "refunding"])
async def test_only_a_completed_swap_is_collected(stage: Stage, copy: Copy, status: str) -> None:
    await finished(stage, copy)
    await copy.find_deposits()

    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE swaps SET status = $1", status)

    stage.clock.advance(WATCH + 1)
    await stage.finish(copy)
    assert await stage.column(COLLECTIONS) == []


async def test_a_read_that_is_not_complete_does_not_start_a_collection(stage: Stage, copy: Copy) -> None:
    network = stage.networks["ETH"]
    assert isinstance(network, MemoryNetwork)
    swap = await finished(stage, copy)
    await copy.find_deposits()
    network.read_limit = 1
    network.pay("somebody-else", Decimal(1))
    stage.deposit(swap, "0.3")
    stage.clock.advance(WATCH + 1)
    await copy.find_deposits()
    assert (await stage.column(COLLECTIONS), len(await stage.column("SELECT id FROM deposits"))) == ([], 1)

    network.read_limit = None
    await assert_returned_and_collected(stage, copy, swap)


async def test_a_deposit_just_before_the_end_of_watching_goes_back_and_only_the_rest_is_collected(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    await copy.find_deposits()
    stage.clock.advance(WATCH - 1)
    stage.deposit(swap, "0.3")
    stage.clock.advance(2)

    for _ in range(3):
        await copy.find_deposits()
        await copy.pay_out("ETH")
        assert await stage.column(PAYMENTS) == ["payout confirmed"]

    stage.networks["ETH"].mine(6)
    await copy.find_deposits()
    assert await stage.column(PAYMENTS) == ["payout confirmed", "refund queued"]

    await copy.pay_out("ETH")
    stage.networks["ETH"].mine(5)
    await copy.pay_out("ETH")
    await copy.find_deposits()
    assert await stage.column(PAYMENTS) == ["payout confirmed", "refund sent"]

    await assert_returned_and_collected(stage, copy, swap)


async def test_money_that_is_not_confirmed_when_the_watch_ends_stays_on_the_address(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    network = InterferingNetwork(stage.networks["ETH"])

    async def pay_too_late() -> None:
        network.after.clear()
        stage.deposit(swap, "0.3")

    async with stage.copy(ETH=network) as late:
        await late.find_deposits()
        network.after["find_deposits"] = pay_too_late
        stage.clock.advance(WATCH + 1)
        await stage.finish(late)

    assert (collected(stage), stage.networks["ETH"].held(swap["deposit_address"])) == ([WHOLE], Decimal("0.3"))


@pytest.mark.parametrize("kind", [TxKind.DEAD, TxKind.REVERTED])
async def test_a_deposit_that_will_never_go_through_does_not_hold_back_the_collection(stage: Stage, copy: Copy, kind: TxKind) -> None:
    _, lost = await lose_a_further_deposit(stage, copy)
    force(stage, lost, kind, 6 if kind is TxKind.REVERTED else 0)
    await end_the_watch(stage, copy)
    await assert_collected_once(stage, copy)


async def test_a_vanished_deposit_holds_back_the_collection_for_a_day(stage: Stage, copy: Copy) -> None:
    swap, lost = await lose_a_further_deposit(stage, copy)
    started = stage.clock()
    await wait_until_given_up(stage)
    assert timedelta(seconds=DAY) <= stage.clock() - started < timedelta(seconds=WHILE_LOST)

    await stage.finish(copy)
    assert collected(stage) == [WHOLE]

    bring_back(stage, lost)
    await assert_returned_and_collected(stage, copy, swap)


async def test_a_deposit_with_a_confirmation_is_waited_for_however_long_it_takes(stage: Stage, copy: Copy) -> None:
    _, waiting = await lose_a_further_deposit(stage, copy)
    force(stage, waiting, TxKind.PENDING, 1)
    await wait_until_given_up(stage)

    assert await stage.column(COLLECTIONS) == []


@pytest.mark.parametrize("moment", ["before the collection", "before the signing"])
async def test_a_vanished_deposit_that_is_back_unnoticed_is_not_collected(stage: Stage, copy: Copy, moment: str) -> None:
    swap, lost = await lose_a_further_deposit(stage, copy)
    eth = stage.networks["ETH"]
    network = InterferingNetwork(eth)

    async def come_back() -> None:
        network.before.clear()
        eth.bring_back(lost)
        eth.mine(6)

    async with stage.copy(ETH=network) as quiet:
        network.before["balance" if moment == "before the collection" else "sign"] = come_back
        await wait_until_given_up(stage, network)
        await stage.finish(quiet)
        assert (collected(stage), eth.held(swap["deposit_address"])) == ([WHOLE], Decimal("0.3"))

        stage.clock.advance(HOUR)
        await stage.finish(quiet)

    assert (stage.refunded(swap), eth.held(swap["deposit_address"])) == (["0.2999"], 0)


async def test_a_collection_waits_for_the_refund_of_a_deposit_that_came_back(stage: Stage, copy: Copy) -> None:
    swap, lost = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    bring_back(stage, lost)
    await copy.find_deposits()
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep queued", "refund queued"]

    await copy.pay_out("ETH")
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep queued", "refund sent"]

    await assert_returned_and_collected(stage, copy, swap)


async def test_an_address_the_owner_emptied_is_left_alone_while_a_deposit_may_come_back(stage: Stage, copy: Copy) -> None:
    network = InterferingNetwork(stage.networks["ETH"])
    await lose_a_further_deposit(stage, copy, "0.003")
    network.outdated_balance = Decimal("0.003")

    await wait_until_given_up(stage, network)

    assert (await stage.column(COLLECTIONS), await stage.column("SELECT payment_id FROM collections")) == ([], [None])


async def test_an_address_with_a_failed_refund_is_skipped(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    await copy.find_deposits()
    stage.deposit(swap, "0.3")
    stage.networks["ETH"].mine(6)
    await copy.find_deposits()
    await copy.pay_out("ETH")
    [*_, refund] = await stage.tx_hashes()
    force(stage, str(refund), TxKind.DEAD)
    await end_the_watch(stage, copy)
    await stage.finish(copy)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "refund failed"]


async def test_an_address_with_a_deposit_smaller_than_the_fee_is_skipped(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    await copy.find_deposits()
    stage.deposit(swap, "0.00005")
    await stage.finish(copy)
    await end_the_watch(stage, copy)
    await stage.finish(copy)

    assert await stage.column(PAYMENTS) == ["payout confirmed", "refund failed"]


@pytest.mark.parametrize("limit_now", [DEPOSIT_LIMITS.further_deposits, 2 * DEPOSIT_LIMITS.further_deposits], ids=["the same", "raised"])
async def test_an_address_at_the_limit_of_further_deposits_is_skipped(stage: Stage, copy: Copy, limit_now: int) -> None:
    swap = await finished(stage, copy)
    await return_deposits_up_to_the_limit(stage, copy, swap)

    async with stage.copy(Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, further_deposits=limit_now))) as later:
        await end_the_watch(stage, later)
        await stage.finish(later)

    assert await stage.column(COLLECTIONS) == []


async def test_an_address_an_older_copy_flooded_without_a_limit_is_skipped(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    await return_deposits_up_to_the_limit(stage, copy, swap)
    tx_hash = stage.deposit(swap, "0.3")
    force(stage, tx_hash, TxKind.DEAD)
    await stage.note_deposit_as_an_older_copy(swap, tx_hash, "0.3", is_main=False)
    stage.clock.advance(WATCH + 1)

    async with session(stage.database_url) as older_copy:
        await older_copy.execute("UPDATE deposits SET state = 'dead' WHERE tx_hash = $1", tx_hash)
        await older_copy.execute("UPDATE chain_state SET read_through = $1 WHERE asset = 'ETH'", stage.clock())
        await older_copy.execute("UPDATE swaps SET is_deposit_limit_reached = false")

    await stage.finish(copy)
    assert await stage.column("SELECT is_deposit_limit_reached FROM swaps") == [False]
    assert await stage.column(COLLECTIONS) == []


async def test_a_balance_smaller_than_the_fee_is_tried_a_few_times_and_then_left(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await watched_to_the_end(stage, copy)
    stage.networks["ETH"].fee = Decimal(1)

    for tries in range(1, COLLECTION_LIMITS.tries + 1):
        await use_up_the_retries(stage, copy)
        assert await stage.column(COLLECTIONS) == ["failed"] * tries

        await copy.find_deposits()
        assert len(await stage.column(COLLECTIONS)) == tries

        stage.clock.advance(DAY)
        await copy.find_deposits()

    assert signed_collections(stage, eth) == COLLECTION_LIMITS.tries * (len(RETRIES) + 1)

    stage.networks["ETH"].fee = FEE
    stage.clock.advance(10 * DAY)
    await stage.finish(copy)
    assert (await stage.column(COLLECTIONS), collected(stage)) == (["failed"] * COLLECTION_LIMITS.tries, [])
    assert await stage.column("SELECT status FROM swaps") == ["completed"]


async def test_an_empty_address_is_looked_at_a_few_times_and_then_left(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await finished(stage, copy)
    eth.outdated_balance = Decimal(0)
    await end_the_watch(stage, copy)

    for _ in range(5 * COLLECTION_LIMITS.tries):
        stage.clock.advance(DAY / 2)
        await copy.find_deposits()

    assert (eth.calls.count("balance"), await stage.column(COLLECTIONS)) == (COLLECTION_LIMITS.tries, [])


@pytest.mark.parametrize("kind", [TxKind.DEAD, TxKind.REVERTED])
async def test_a_failed_collection_is_tried_again_the_next_day_and_the_swap_does_not_notice(stage: Stage, copy: Copy, kind: TxKind) -> None:
    swap, tx_hash = await collection_sent(stage, copy)
    shown = await shown_to_the_user(stage, swap)
    stage.networks["ETH"].forget(tx_hash)
    force(stage, tx_hash, kind)
    await stage.finish(copy)
    assert await stage.column(COLLECTIONS) == ["failed"]
    assert await shown_to_the_user(stage, swap) == shown

    stage.clock.advance(DAY)
    await stage.finish(copy)
    assert (await stage.column(COLLECTIONS), collected(stage)) == (["failed", "confirmed"], [WHOLE])


@pytest.mark.parametrize("ending", [TxKind.UNKNOWN, TxKind.PENDING, TxKind.CONFIRMED])
async def test_a_collection_that_can_still_go_through_is_never_signed_again(
    stage: Stage, copy: Copy, eth: InterferingNetwork, ending: TxKind
) -> None:
    swap, tx_hash = await collection_sent(stage, copy)
    force(stage, tx_hash, TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    assert (await stage.column(COLLECTIONS), await stage.status(swap)) == (["failed"], "completed")

    force(stage, tx_hash, ending, 6 if ending is TxKind.CONFIRMED else 0)

    for _ in range(4):
        stage.clock.advance(DAY)
        await copy.work()

    assert (await stage.column(COLLECTIONS), signed_collections(stage, eth)) == (["failed"], 1)

    force(stage, tx_hash, TxKind.DEAD)
    stage.clock.advance(DAY)
    await copy.work()
    await copy.work()
    assert signed_collections(stage, eth) == (1 if ending is TxKind.CONFIRMED else 2)


async def test_a_given_up_collection_is_asked_about_only_now_and_then(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    _, tx_hash = await collection_sent(stage, copy)
    force(stage, tx_hash, TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    eth.calls.clear()
    await let_time_pass(stage, copy, HOUR)

    assert eth.calls.count("tx_state") == HOUR // COLLECTION_LIMITS.given_up_check_seconds


async def test_a_refund_never_leaves_beside_a_given_up_collection(stage: Stage, copy: Copy) -> None:
    _, lost = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    await copy.pay_out("ETH")
    [*_, tx_hash] = await stage.tx_hashes()
    force(stage, str(tx_hash), TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    bring_back(stage, lost)
    await copy.find_deposits()
    await let_time_pass(stage, copy, 20 * MINUTE)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep failed", "refund queued"]

    force(stage, str(tx_hash), TxKind.DEAD)
    await let_time_pass(stage, copy, 20 * MINUTE)
    assert await stage.column(PAYMENTS) == ["payout confirmed", "sweep failed", "refund sent"]


async def test_a_users_payment_goes_before_a_collection_queued_earlier(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await queue_a_collection_and_then_a_payout(stage, copy, eth)
    await copy.pay_out("ETH")

    assert eth.receivers == [OTHER_ETH, stage.networks["ETH"].payout_address()]


async def test_a_sent_collection_is_checked_after_the_payments_of_users_are_sent(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await collection_sent(stage, copy)
    await stage.queue_payout(copy, **TO_OTHER_ETH)
    eth.calls.clear()
    await copy.pay_out("ETH")

    assert eth.calls == ["sign", "broadcast", "tx_state", "broadcast"]


async def test_no_collection_is_signed_while_the_network_does_not_answer_about_a_user(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await queue_a_collection_and_then_a_payout(stage, copy, eth)
    eth.after["sign"] = eth.before["check_testnet"] = provider_down
    await copy.pay_out("ETH")

    assert eth.receivers == [OTHER_ETH]


async def test_no_collection_is_queued_after_a_read_of_a_node_that_stands_still(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await finished(stage, copy)
    await collection_sent(stage, copy)
    stage.networks["ETH"].mine(6)
    await copy.pay_out("ETH")
    eth.stands_still = True
    await copy.find_deposits()
    assert (await stage.column(COLLECTIONS), eth.calls.count("balance")) == (["confirmed"], 1)

    eth.stands_still = False
    await copy.find_deposits()
    assert await stage.column(COLLECTIONS) == ["confirmed", "queued"]


async def test_an_outage_holds_back_a_collection_and_moves_its_next_attempt(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await watched_to_the_end(stage, copy)
    stage.networks["ETH"].refused_addresses.add(stage.networks["ETH"].payout_address())
    await copy.pay_out("ETH")
    stage.networks["ETH"].refused_addresses.clear()
    eth.stands_still = True

    for _ in range(HOUR // MINUTE):
        await copy.find_deposits()
        await copy.pay_out("ETH")
        stage.clock.advance(MINUTE)

    assert (await stage.column(COLLECTIONS), signed_collections(stage, eth)) == (["retry_wait"], 1)

    eth.stands_still = False
    await copy.find_deposits()
    await copy.pay_out("ETH")
    assert signed_collections(stage, eth) == 1

    stage.clock.advance(MINUTE)
    await assert_collected_once(stage, copy)


async def test_a_sent_collection_waits_for_the_end_of_an_outage(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    await collection_sent(stage, copy)
    eth.stands_still = True
    await copy.find_deposits()
    stage.clock.advance(2 * MINUTE)
    await copy.find_deposits()
    eth.calls.clear()
    await let_time_pass(stage, copy, 2 * HOUR)
    assert (await stage.column(COLLECTIONS), eth.calls) == (["sent"], [])

    eth.stands_still = False
    await copy.find_deposits()
    await assert_collected_once(stage, copy)


async def test_collections_go_one_at_a_time_and_a_refused_one_does_not_hold_back_the_next(stage: Stage, copy: Copy) -> None:
    first, second, third = [await finished(stage, copy) for _ in range(3)]
    await end_the_watch(stage, copy)
    await copy.find_deposits()
    assert await stage.column(COLLECTIONS) == ["queued"]

    stage.networks["ETH"].refused_addresses.add(stage.networks["ETH"].payout_address())
    await copy.pay_out("ETH")
    stage.networks["ETH"].refused_addresses.clear()
    await copy.find_deposits()
    await copy.pay_out("ETH")
    await copy.find_deposits()
    assert await stage.column(COLLECTIONS) == ["retry_wait", "sent"]

    stage.clock.advance(MINUTE)
    await stage.finish(copy, passes=8)
    assert (await stage.column(COLLECTIONS), collected(stage)) == (["confirmed"] * 3, [WHOLE] * 3)
    assert [stage.networks["ETH"].held(swap["deposit_address"]) for swap in (first, second, third)] == [0] * 3


async def test_a_collection_that_waits_for_a_users_deposit_does_not_hold_back_the_next(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    _, returned = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    force(stage, returned, TxKind.PENDING, 1)
    stage.clock.advance(HOUR)
    await copy.find_deposits()
    await watched_to_the_end(stage, copy)
    await stage.finish(copy)

    assert (await stage.column(COLLECTIONS), signed_collections(stage, eth)) == (["queued", "confirmed"], 1)


async def test_a_collection_does_not_count_in_the_funds_or_the_daily_limit(stage: Stage, copy: Copy) -> None:
    async def committed() -> object:
        async with stage.pooled_session() as connection:
            return await read_commitments(connection, "ETH", stage.clock() - timedelta(days=9), Wallet(Decimal(1), stage.clock()))

    nothing = await committed()
    _, tx_hash = await collection_sent(stage, copy)
    assert await committed() == nothing

    force(stage, tx_hash, TxKind.UNKNOWN)
    await let_time_pass(stage, copy, HOUR + 2 * MINUTE)
    assert (await stage.column(COLLECTIONS), await committed()) == (["failed"], nothing)


async def test_a_collection_is_told_to_the_reader_of_deposits(stage: Stage, copy: Copy) -> None:
    swap, tx_hash = await collection_sent(stage, copy)

    async with stage.pooled_session() as connection:
        assert await read_payments_from(connection, "ETH", [swap["deposit_address"]]) == {swap["deposit_address"]: {tx_hash}}


@pytest.mark.parametrize(("moment", "call"), [*CRASH_POINTS, ("before", "balance"), ("after", "balance")])
async def test_a_crash_at_any_moment_never_collects_twice(stage: Stage, copy: Copy, moment: str, call: str) -> None:
    await finished(stage, copy)
    await copy.find_deposits()
    stage.clock.advance(WATCH + 1)
    network = InterferingNetwork(stage.networks["ETH"])
    getattr(network, moment)[call] = crash

    async with stage.copy(ETH=network) as crashing:
        if call == "deposit_state":
            await stage.finish(crashing)
        else:
            with pytest.raises(Crash):
                await stage.finish(crashing)

    await assert_collected_once(stage, copy)


@pytest.mark.parametrize("table", ["collections", "payments"])
async def test_a_crash_while_a_collection_is_being_saved_leaves_nothing_behind(stage: Stage, copy: Copy, table: str) -> None:
    await finished(stage, copy)
    await copy.find_deposits()
    stage.clock.advance(WATCH + 1)
    await stage.assert_a_read_crashes_on(copy, table)
    assert await stage.column("SELECT count(*) FROM collections UNION ALL SELECT count(*) FROM payments WHERE kind = 'sweep'") == [0, 0]

    await stage.finish(copy)
    assert collected(stage) == [WHOLE]


async def test_two_copies_collect_once(stage: Stage, copy: Copy) -> None:
    await finished(stage, copy)
    await copy.find_deposits()
    stage.clock.advance(WATCH + 1)
    networks = two_meeting_networks(stage.networks["ETH"])
    networks[0].after["balance"] = networks[1].after["balance"] = networks[0].after["sign"]
    await stage.work_in_two_copies(networks)
    await stage.finish(copy)

    assert (await stage.column(COLLECTIONS), collected(stage)) == (["confirmed"], [WHOLE])
    assert await stage.column("SELECT tries FROM collections") == [1]


def note_a_deposit_after(stage: Stage, eth: InterferingNetwork, swap: dict[str, str], call: str) -> None:
    async def note() -> None:
        eth.after.clear()
        await stage.note_deposit_as_an_older_copy(swap, stage.deposit(swap, "0.3"), "0.3", is_main=False)

    eth.after[call] = note


async def test_a_deposit_another_copy_notes_during_the_balance_check_stops_the_collection(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    note_a_deposit_after(stage, eth, await finished(stage, copy), "balance")
    await end_the_watch(stage, copy)
    assert await stage.column(COLLECTIONS) == []


async def test_a_deposit_another_copy_notes_during_the_signing_stops_the_collection(stage: Stage, copy: Copy, eth: InterferingNetwork) -> None:
    swap = await watched_to_the_end(stage, copy)
    note_a_deposit_after(stage, eth, swap, "sign")
    await copy.pay_out("ETH")
    assert (await stage.column(COLLECTIONS), collected(stage)) == (["queued"], [])

    await assert_returned_and_collected(stage, copy, swap)


async def test_many_finished_swaps_are_collected_by_two_busy_copies_once_each(stage: Stage, copy: Copy) -> None:
    for _ in range(4):
        await finished(stage, copy)

    await copy.find_deposits()
    stage.clock.advance(WATCH + 1)

    async with stage.copy() as other:
        for _ in range(12):
            await asyncio.gather(copy.work(), other.work())
            stage.networks["ETH"].mine(6)

    assert collected(stage) == [WHOLE] * 4
