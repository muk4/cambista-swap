import logging
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, override

import pytest
from database_session import session
from deposit_steps import CONFIRMING, PAYING_OUT, SECOND_REFUND_QUEUED, advance_to, finished, swap_at
from failing_payments import OTHER_ETH, TO_OTHER_ETH, force
from interfering_network import InterferingNetwork, provider_down, two_meeting_networks
from paid_from import unpaid
from swapping import REFUND_ETH, SOL_TO_ETH
from vanishing_deposits import DAY, GONE, PAYMENTS, detected, lost, vanished, wait_until_gone

from cambista.chains.base import TxKind
from cambista.config import DEPOSIT_LIMITS, OFFER, Config

if TYPE_CHECKING:
    from stage import Copy, Stage

    from cambista.chains.base import ChainAdapter, Cursor, Deposit, Reading, SignedTx, Transfer, TxState, WatchedAddresses

pytestmark = pytest.mark.anyio

RETURNED = 10
RARELY_ASKED = Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, counted_silence_seconds=DAY))
DUST = "0.00005"
PAID = "SELECT EXISTS (SELECT FROM payments WHERE deposit_id = deposits.id) FROM deposits ORDER BY id"
LIMIT_LINE = "error deposit_limit"
DEPOSITS = "SELECT count(*) FROM deposits"
MAIN = "SELECT is_main FROM deposits ORDER BY id"
MOST_EVENTS_OF_A_SWAP = 150


class NotedAddresses(InterferingNetwork):
    def __init__(self, network: ChainAdapter) -> None:
        super().__init__(network)
        self.addresses: list[str] = []
        self.asked: set[str] = set()

    @override
    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        self.addresses = [*addresses]

        return await super().find_deposits(addresses, cursor)

    @override
    async def deposit_state(self, deposit: Deposit) -> TxState:
        self.asked.add(deposit.tx_hash)

        return await super().deposit_state(deposit)


class ThrottledNetwork(InterferingNetwork):
    def __init__(self, network: ChainAdapter) -> None:
        super().__init__(network)
        self.before["check_testnet"] = provider_down
        self.signings_left = 0
        self.signed: list[Transfer] = []

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        if self.signings_left == 0:
            await provider_down()

        self.signings_left -= 1
        self.signed.append(transfer)

        return await super().sign(transfer)


class NotedTransactions(InterferingNetwork):
    def __init__(self, network: ChainAdapter) -> None:
        super().__init__(network)
        self.asked: list[str] = []

    @override
    async def tx_state(self, tx: SignedTx) -> TxState:
        self.asked.append(tx.tx_hash)

        return await super().tx_state(tx)


@pytest.fixture
def eth(stage: Stage) -> NotedAddresses:
    return NotedAddresses(stage.networks["ETH"])


def flood(stage: Stage, swap: dict[str, str], deposits: int, amount: str = DUST) -> list[str]:
    return [stage.deposit(swap, amount) for _ in range(deposits)]


async def queue_further_refunds(stage: Stage, copy: Copy, deposits: int) -> dict[str, str]:
    flooded = await finished(stage, copy)
    flood(stage, flooded, deposits, "0.3")
    stage.networks["ETH"].mine(6)
    await copy.find_deposits()

    return flooded


async def note_a_flood_as_an_older_copy(stage: Stage, swap: dict[str, str], deposits: int, amount: str = "0.3") -> list[str]:
    tx_hashes = flood(stage, swap, deposits, amount)

    for tx_hash in tx_hashes:
        await stage.note_deposit_as_an_older_copy(swap, tx_hash, amount, is_main=False)

    return tx_hashes


async def queue_the_refunds_as_an_older_copy(stage: Stage) -> None:
    async with session(stage.database_url) as older_copy:
        await older_copy.execute(
            """
            INSERT INTO payments (kind, swap_id, deposit_id, asset, to_address, amount, status)
            SELECT 'refund', swaps.id, deposits.id, 'ETH', refund_address, amount, 'queued'
            FROM deposits JOIN swaps ON swaps.id = swap_id WHERE NOT is_main
            """
        )


async def make_main_as_an_older_copy(stage: Stage, tx_hash: str) -> None:
    async with session(stage.database_url) as older_copy:
        await older_copy.execute("UPDATE deposits SET is_main = false")
        await older_copy.execute("UPDATE deposits SET is_main = true WHERE tx_hash = $1", tx_hash)


async def lose_the_first_of_a_flood(stage: Stage, copy: Copy, swap: dict[str, str], deposits: int) -> list[str]:
    await vanished(stage, copy, swap)

    return await note_a_flood_as_an_older_copy(stage, swap, deposits, "0.01")


async def flooded_after_the_end(stage: Stage, copy: Copy) -> dict[str, str]:
    swap = await finished(stage, copy)
    flood(stage, swap, RETURNED + 3, "0.3")

    return swap


async def let_a_day_pass(stage: Stage) -> None:
    async with stage.copy(RARELY_ASKED) as copy:
        stage.clock.advance(DAY)
        await copy.find_deposits()


async def limit_lines(stage: Stage, swap: dict[str, str]) -> int:
    return (await stage.log(swap)).count(LIMIT_LINE)


async def assert_paid_out_and_ten_returned(stage: Stage, swap: dict[str, str]) -> None:
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.2999"] * RETURNED)
    assert len(await stage.tx_hashes()) == RETURNED + 1
    assert (await limit_lines(stage, swap), (await stage.read(swap))["leaves_further_deposits"]) == (1, True)


def test_the_limit_comes_from_the_requirements() -> None:
    assert (DEPOSIT_LIMITS.further_deposits, Config(database_url="").deposit_limits) == (RETURNED, DEPOSIT_LIMITS)


@pytest.mark.parametrize(
    "steps", [[], CONFIRMING, PAYING_OUT, [*CONFIRMING, "end"]], ids=["with the main one", "confirming", "paying out", "completed"]
)
async def test_ten_further_deposits_go_back_and_later_ones_of_the_same_read_stay(stage: Stage, copy: Copy, steps: list[str]) -> None:
    swap = await swap_at(stage, copy, steps)

    if not steps:
        stage.deposit(swap)

    flood(stage, swap, RETURNED + 3, "0.3")
    await stage.finish(copy, passes=RETURNED + 5)

    await assert_paid_out_and_ten_returned(stage, swap)
    assert await stage.column(DEPOSITS) == [RETURNED + 1]
    assert stage.networks["ETH"].held(swap["deposit_address"]) == Decimal("0.01") + 3 * Decimal("0.3")


async def test_the_limit_is_reached_by_the_tenth_further_deposit_and_then_the_address_is_watched_no_more(
    stage: Stage, copy: Copy, eth: NotedAddresses
) -> None:
    swap = await finished(stage, copy)

    for returned in range(1, RETURNED + 1):
        assert (await limit_lines(stage, swap), (await stage.read(swap))["leaves_further_deposits"]) == (0, False)
        stage.deposit(swap, "0.3")
        await copy.find_deposits()
        assert (eth.addresses, await stage.column(DEPOSITS)) == ([swap["deposit_address"]], [returned + 1])

    assert (await stage.log(swap))[-2:] == ["deposit_detected 0.3 ETH", LIMIT_LINE]
    stage.deposit(swap, "0.3")
    await stage.finish(copy, passes=RETURNED + 5)

    assert eth.addresses == []
    await assert_paid_out_and_ten_returned(stage, swap)


async def test_a_deposit_counts_whatever_its_amount_and_its_fate(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)
    await detected(stage, copy, swap)
    flood(stage, swap, 4)
    await stage.finish(copy)
    assert (await stage.status(swap), await limit_lines(stage, swap)) == ("completed", 0)

    flood(stage, swap, RETURNED - 5, "0.3")
    stage.deposit(swap, "0.7")
    await stage.finish(copy, passes=RETURNED + 5)

    assert (stage.refunded(swap), await limit_lines(stage, swap)) == (["0.2999"] * (RETURNED - 5), 1)


async def test_a_flood_costs_as_little_as_ten_deposits(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: NotedAddresses, caplog: pytest.LogCaptureFixture
) -> None:
    stage.deposit(swap)
    flood(stage, swap, 2000)
    await copy.find_deposits()
    assert (eth.calls.count("deposit_state"), await stage.column(DEPOSITS)) == (RETURNED + 1, [RETURNED + 1])

    await stage.finish(copy)
    assert (await stage.status(swap), eth.calls.count("sign")) == ("completed", RETURNED)

    eth.calls.clear()
    flood(stage, swap, 2000)
    await stage.finish(copy)

    assert (set(eth.calls), eth.addresses) == ({"find_deposits"}, [])
    assert [record for record in caplog.records if record.exc_info] == []
    assert len([record for record in caplog.records if swap["id"] in record.getMessage() and record.levelno >= logging.WARNING]) == 1


async def test_the_console_of_a_swap_at_its_limit_is_short(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    stage.deposit(swap)
    flood(stage, swap, 500, "0.3")

    for _ in range((RETURNED + 2) * (OFFER.asset("ETH").confirmations + 1)):
        await copy.work()
        stage.networks["ETH"].mine()
        stage.networks["SOL"].mine()

    await assert_paid_out_and_ten_returned(stage, swap)
    assert len(await stage.log(swap)) < MOST_EVENTS_OF_A_SWAP


async def test_a_flood_holds_back_neither_the_deposit_nor_the_expiry_of_another_swap(stage: Stage, copy: Copy, eth: NotedAddresses) -> None:
    flooded, expiring = await stage.create(), await stage.create()
    stage.clock.advance(1)
    honest = await stage.create()
    stage.deposit(flooded)
    flood(stage, flooded, 500)
    stage.networks["ETH"].mine(6)
    stage.deposit(honest)
    stage.networks["ETH"].mine(6)
    answers = iter(range(1))

    async def answer_once() -> None:
        if next(answers, None) is None:
            await provider_down()

    eth.before["deposit_state"] = answer_once
    await copy.find_deposits()
    assert [await stage.status(swap) for swap in (flooded, honest)] == ["confirming", "paying_out"]

    stage.clock.advance(Config.deposit_window_seconds)
    await copy.find_deposits()
    assert await stage.status(expiring) == "expired"


async def test_a_replacement_made_before_the_flood_is_paid_out(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    await lost(stage, copy, swap)
    stage.deposit(swap)
    flood(stage, swap, 50, "0.3")
    await stage.finish(copy, passes=RETURNED + 5)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.2999"] * (RETURNED - 1))


async def test_when_the_main_deposit_is_gone_after_a_flood_the_swap_ends_with_the_notice(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    main = await detected(stage, copy, swap)
    force(stage, main, TxKind.PENDING)
    flood(stage, swap, 50)
    await stage.finish(copy)
    assert await stage.column(PAYMENTS) == ["refund failed"] * RETURNED

    force(stage, main, TxKind.UNKNOWN)
    await wait_until_gone(stage, copy)
    stage.deposit(swap)
    await stage.finish(copy)
    assert (await stage.column(MAIN), await stage.status(swap)) == ([True] + [False] * RETURNED, "confirming")
    assert (await stage.read(swap))["leaves_further_deposits"] is True

    await let_a_day_pass(stage)

    body = await stage.read(swap)
    assert (body["status"], body["reason"], body["leaves_further_deposits"]) == ("failed", "no_confirmations", True)
    assert (await stage.tx_hashes(), stage.networks["ETH"].held(swap["deposit_address"])) == ([], Decimal("0.02") + 50 * Decimal(DUST))


async def test_a_deposit_over_the_limit_neither_takes_the_place_of_a_lost_main_one_nor_keeps_the_swap_from_ending(
    stage: Stage, copy: Copy, swap: dict[str, str]
) -> None:
    noted = await lose_the_first_of_a_flood(stage, copy, swap, RETURNED + 1)

    for tx_hash in noted[:RETURNED]:
        force(stage, tx_hash, TxKind.UNKNOWN)

    await wait_until_gone(stage, copy)
    await stage.finish(copy)

    assert (await stage.status(swap), await stage.column(MAIN)) == ("confirming", [True] + [False] * (RETURNED + 1))

    await let_a_day_pass(stage)
    assert (await stage.status(swap), await stage.column(PAYMENTS)) == ("failed", [])


async def test_a_flood_that_an_older_copy_noted_is_neither_asked_about_nor_returned(stage: Stage, copy: Copy, eth: NotedAddresses) -> None:
    swap = await finished(stage, copy)
    await note_a_flood_as_an_older_copy(stage, swap, 50)
    eth.calls.clear()
    await copy.find_deposits()
    assert eth.calls.count("deposit_state") == RETURNED

    await stage.finish(copy, passes=RETURNED + 5)

    assert eth.addresses == []
    await assert_paid_out_and_ten_returned(stage, swap)


async def test_a_flood_saved_by_an_older_copy_that_also_moved_the_cursor_still_reaches_the_limit(
    stage: Stage, copy: Copy, eth: NotedAddresses
) -> None:
    swap = await finished(stage, copy)
    await note_a_flood_as_an_older_copy(stage, swap, 50)
    read = await stage.networks["ETH"].find_deposits(unpaid(swap["deposit_address"]), None)

    async with session(stage.database_url) as older_copy:
        await older_copy.execute("UPDATE chain_state SET watch_cursor = $1 WHERE asset = 'ETH'", read.cursor)

    await copy.find_deposits()
    assert (await limit_lines(stage, swap), (await stage.read(swap))["leaves_further_deposits"]) == (1, True)

    await stage.finish(copy, passes=RETURNED + 5)

    assert eth.addresses == []
    await assert_paid_out_and_ten_returned(stage, swap)


async def test_a_throttled_network_sends_payouts_and_first_refunds_before_the_refunds_of_a_flood(stage: Stage) -> None:
    network = ThrottledNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        flooded = await queue_further_refunds(stage, copy, RETURNED)
        assert await stage.column(PAYMENTS) == ["payout confirmed"] + ["refund queued"] * RETURNED

        await stage.queue_payout(copy, **SOL_TO_ETH)
        await stage.queue_refund(copy)
        await stage.queue_payout(copy, **TO_OTHER_ETH)

        for _ in range(4):
            network.signings_left = 1
            await copy.pay_out("ETH")
            stage.networks["ETH"].mine(6)

        sent = [(transfer.from_index is None, transfer.to_address, str(transfer.amount.normalize())) for transfer in network.signed]
        assert sent == [(True, REFUND_ETH, "0.00485"), (False, REFUND_ETH, "0.5"), (True, OTHER_ETH, "0.00485"), (False, REFUND_ETH, "0.3")]

        network.signings_left = RETURNED
        await stage.finish(copy, passes=RETURNED + 5)

    assert stage.refunded(flooded).count("0.2999") == RETURNED


async def test_a_payout_is_followed_before_the_refunds_of_a_flood_sent_earlier(stage: Stage) -> None:
    network = NotedTransactions(stage.networks["ETH"])

    async with stage.copy(ETH=network) as copy:
        await queue_further_refunds(stage, copy, 1)
        await copy.pay_out("ETH")
        await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("ETH")

        network.asked.clear()
        await copy.pay_out("ETH")

        refund, payout = (await stage.tx_hashes())[1:]
        assert network.asked == [payout, refund]


async def test_a_refund_over_the_limit_that_an_older_copy_queued_is_never_signed(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    stage.networks["ETH"].mine(6)
    await note_a_flood_as_an_older_copy(stage, swap, 50)

    await queue_the_refunds_as_an_older_copy(stage)

    await stage.finish(copy, passes=RETURNED + 5)

    await assert_paid_out_and_ten_returned(stage, swap)


@pytest.mark.parametrize("are_refunds_queued", [False, True], ids=["only noted", "with queued refunds"])
async def test_a_flood_that_an_older_copy_left_behind_takes_no_places_of_another_swap(stage: Stage, copy: Copy, *, are_refunds_queued: bool) -> None:
    flooded = await finished(stage, copy)
    stage.networks["ETH"].mine(6)
    await note_a_flood_as_an_older_copy(stage, flooded, 50)

    if are_refunds_queued:
        await queue_the_refunds_as_an_older_copy(stage)

    other = await finished(stage, copy)
    stage.deposit(other, "0.4")
    await stage.finish(copy, passes=RETURNED + 5)

    assert sorted(stage.refunded(other)) == ["0.2999"] * RETURNED + ["0.3999"]


async def test_a_main_deposit_that_an_older_copy_chose_from_a_flood_is_still_paid_out(stage: Stage, copy: Copy, swap: dict[str, str]) -> None:
    noted = await lose_the_first_of_a_flood(stage, copy, swap, 50)

    await make_main_as_an_older_copy(stage, noted[-1])

    await stage.finish(copy, passes=RETURNED + 5)

    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.0099"] * RETURNED)


@pytest.mark.parametrize("first_choice", [0, 30], ids=["the first one", "one over the limit, chosen by an older copy"])
async def test_a_new_main_deposit_changes_nothing_about_which_deposits_go_back(
    stage: Stage, copy: Copy, swap: dict[str, str], eth: NotedAddresses, first_choice: int
) -> None:
    noted = [await detected(stage, copy, swap), *await note_a_flood_as_an_older_copy(stage, swap, 50, "0.01")]
    lost_one = noted[first_choice]

    await make_main_as_an_older_copy(stage, lost_one)

    stage.networks["ETH"].forget(lost_one)
    await copy.find_deposits()
    promised = {*eth.asked}
    stage.networks["ETH"].mine(6)
    stage.clock.advance(GONE)
    await copy.find_deposits()
    assert (await stage.column(MAIN)).index(True) != first_choice

    if first_choice == 0:
        stage.networks["ETH"].bring_back(lost_one)

    await stage.finish(copy, passes=RETURNED + 8)

    assert (eth.asked, promised) == (promised, {*noted[: RETURNED + 1], lost_one})
    assert await stage.column(PAID) == [True] * (RETURNED + 1) + [False] * 40
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], ["0.0099"] * RETURNED)


@pytest.mark.parametrize("payments", [0, 1, 2], ids=["queued", "sent", "confirmed"])
async def test_a_refund_under_way_when_the_limit_is_reached_is_finished(stage: Stage, copy: Copy, payments: int) -> None:
    swap = await finished(stage, copy)
    await advance_to(stage, copy, swap, SECOND_REFUND_QUEUED)

    for _ in range(payments):
        await copy.pay_out("ETH")
        stage.networks["ETH"].mine(3 * payments)

    flood(stage, swap, 20, "0.3")
    await copy.find_deposits()
    assert (await limit_lines(stage, swap), len(await stage.column(PAYMENTS))) == (1, 2)

    await stage.finish(copy, passes=RETURNED + 5)

    await assert_paid_out_and_ten_returned(stage, swap)


async def test_when_a_tiny_deposit_takes_the_place_of_a_lost_one_after_a_flood_the_swap_ends_with_the_notice(
    stage: Stage, copy: Copy, swap: dict[str, str]
) -> None:
    await vanished(stage, copy, swap)
    flood(stage, swap, 50)
    await wait_until_gone(stage, copy)
    stage.deposit(swap)
    await stage.finish(copy)

    body = await stage.read(swap)
    assert (body["status"], body["reason"], body["leaves_further_deposits"]) == ("failed", "below_fee", True)
    assert (await stage.tx_hashes(), stage.networks["ETH"].held(swap["deposit_address"])) == ([], Decimal("0.01") + 50 * Decimal(DUST))


@pytest.mark.parametrize("table", ["chain_state", "swaps", "deposits", "events", "payments", "payment_txs"])
async def test_a_crash_while_saving_a_flood_changes_nothing(stage: Stage, table: str) -> None:
    async with stage.copy() as copy:
        swap = await flooded_after_the_end(stage, copy)
        await stage.work_through_crashes(copy, table)
        await stage.finish(copy, passes=RETURNED + 5)

    await assert_paid_out_and_ten_returned(stage, swap)


async def test_a_crash_around_any_network_call_changes_nothing(stage: Stage, crashing_network: InterferingNetwork) -> None:
    async with stage.copy() as copy:
        swap = await flooded_after_the_end(stage, copy)
        await stage.crash_and_restart(crashing_network)
        await stage.finish(copy, passes=RETURNED + 5)

    await assert_paid_out_and_ten_returned(stage, swap)


async def test_two_copies_reach_the_limit_once(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    async with stage.copy() as copy:
        swap = await finished(stage, copy)
        flood(stage, swap, RETURNED - 2, "0.3")
        await copy.find_deposits()
        flood(stage, swap, 5, "0.3")
        await stage.work_in_two_copies(two_meeting_networks(stage.networks["ETH"]))
        await stage.finish(copy, passes=RETURNED + 5)

    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    await assert_paid_out_and_ten_returned(stage, swap)


async def test_a_read_that_another_copy_overtook_saves_nothing_over_the_limit(stage: Stage, copy: Copy, eth: NotedAddresses) -> None:
    swap = await finished(stage, copy)

    async with stage.copy() as other:

        async def let_the_other_copy_reach_the_limit() -> None:
            eth.before.clear()
            flood(stage, swap, RETURNED, "0.3")
            await other.find_deposits()
            flood(stage, swap, 3, "0.3")

        eth.before["find_deposits"] = let_the_other_copy_reach_the_limit
        await copy.find_deposits()
        assert (await stage.column(DEPOSITS), await limit_lines(stage, swap)) == ([RETURNED + 1], 1)

        await stage.finish(copy, passes=RETURNED + 5)

    await assert_paid_out_and_ten_returned(stage, swap)
