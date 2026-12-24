import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import session
from failing_payments import PAYOUT, REFUND, breaking, force, get_stuck, wait_out
from interfering_network import InterferingNetwork, meeting, provider_down
from serving import eventually, outside_world
from stage import wait_until_blocked
from swapping import REFUND_ETH, SOL_TO_ETH, create, refusal, swapping, told

from cambista.chains.base import RejectedError, TxKind
from cambista.config import DEPOSIT_LIMITS, OFFER, Config
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from httpx import AsyncClient
    from interfering_network import Interference
    from stage import Copy, Stage

    from cambista.chains.base import ChainAdapter

pytestmark = pytest.mark.anyio

MARGIN_SECONDS = Config(database_url="").settled_payout_margin_seconds
DEADLINE_SECONDS = Config(database_url="").deposit_window_seconds
IMPATIENT = Config(database_url="", shown_balance_wait_seconds=0.05)
PATIENT = Config(database_url="", shown_balance_wait_seconds=3600)
PATIENT_WITH_ONE_CONNECTION = replace(PATIENT, database_max_connections=1)
OUT_OF_SOL = refusal(503, "NO_LIQUIDITY", asset="SOL")
TOO_MANY = refusal(503, "SWAP_LIMIT")
FINAL = ["completed", "expired", "refunded", "failed"]
INSERT_LIKE_AN_OLDER_COPY = """
    INSERT INTO swaps (id, deposit_asset, payout_asset, rate_type, status, deposit_amount, payout_amount, rate, fee,
        payout_address, refund_address, deposit_index, deposit_address, expires_at)
    VALUES (gen_random_uuid(), 'ETH', 'SOL', $1, 'waiting_deposit', 0.01, $2, $3, 0.03, 'old', 'old', 9, 'memory-eth-9', now())
"""


@asynccontextmanager
async def server(stage: Stage, config: Config | None = None, /, **networks: ChainAdapter) -> AsyncGenerator[AsyncClient]:
    outside = replace(outside_world(), networks={**stage.networks, **networks}, clock=stage.clock)
    settings = replace(config or Config(database_url=""), workers_start_delay_seconds=3600)

    async with swapping(stage.database_url, outside=outside, config=settings) as client:
        yield client


@asynccontextmanager
async def server_and_network(stage: Stage, config: Config | None = None) -> AsyncGenerator[tuple[AsyncClient, InterferingNetwork]]:
    network = InterferingNetwork(stage.networks["SOL"])

    async with server(stage, config, SOL=network) as client:
        yield client, network


async def quoted(stage: Stage, client: AsyncClient | None = None, **asked: str) -> dict[str, object]:
    params = {"deposit_asset": "ETH", "payout_asset": "SOL", "rate_type": "floating", **asked}

    return (await (client or stage.client).get("/quote", params=params)).json()


async def is_maximum(stage: Stage, client: AsyncClient, maximum: str) -> bool:
    return (await quoted(stage, client))["maximum"] == maximum


def wait_for(event: asyncio.Event) -> Interference:
    async def wait() -> None:
        await event.wait()

    return wait


async def free_after_a_minute(stage: Stage) -> object:
    stage.clock.advance(60)

    return (await quoted(stage))["maximum"]


async def set_status(stage: Stage, status: str) -> None:
    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE swaps SET status = $1", status)


def fund(stage: Stage, amount: str, asset: str = "SOL") -> None:
    stage.networks[asset].funds = Decimal(amount)


async def test_a_new_swap_reserves_its_payout_and_the_next_one_gets_the_rest(stage: Stage) -> None:
    fund(stage, "0.4")
    assert await free_after_a_minute(stage) == "0.01855"

    await stage.create()
    assert await free_after_a_minute(stage) == "0.008556"
    assert told(await create(stage.client)) == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.008556")

    await stage.create(amount="0.008556", rate_type="floating")
    assert told(await create(stage.client, amount="0.00125")) == OUT_OF_SOL
    assert await stage.column("SELECT reserved_amount::text FROM swaps ORDER BY deposit_index") == ["0.194000000", "0.165986400"]


async def test_reservations_take_at_most_90_percent_of_the_balance(stage: Stage) -> None:
    fund(stage, "0.2155")
    refused = await create(stage.client)
    fund(stage, "0.2156")
    accepted = await create(stage.client)

    assert told(refused) == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.009997")
    assert accepted.status_code == 201


async def test_a_refused_swap_saves_nothing_and_uses_up_no_deposit_index(stage: Stage) -> None:
    fund(stage, "0.1")
    await create(stage.client)
    assert await stage.column("SELECT count(*) FROM swaps UNION ALL SELECT count(*) FROM events") == [0, 0]

    fund(stage, "1")
    assert (await stage.create())["deposit_address"] == "memory-eth-1"


@pytest.mark.parametrize("rate_type", ["floating", "fixed"])
async def test_two_swaps_at_once_never_reserve_the_same_money(stage: Stage, rate_type: str) -> None:
    fund(stage, "0.3")

    async with server_and_network(stage) as (client, network):
        network.after["balance"] = meeting(2)
        answers = await asyncio.gather(create(client, rate_type=rate_type), create(client, rate_type=rate_type))

    assert sorted(answer.status_code for answer in answers) == [201, 503]
    assert await stage.column("SELECT count(*) FROM swaps") == [1]


async def test_two_server_copies_never_reserve_the_same_money(stage: Stage) -> None:
    networks = [InterferingNetwork(stage.networks["SOL"]) for _ in range(2)]
    fund(stage, "0.7")

    async with server(stage, SOL=networks[0]) as old, server(stage, SOL=networks[1]) as new:
        networks[0].after["balance"] = networks[1].after["balance"] = meeting(8)
        answers = await asyncio.gather(*(create(client) for client in (old, new) for _ in range(4)))

    assert sorted(answer.status_code for answer in answers) == [201] * 3 + [503] * 5
    assert {str(told(answer)) for answer in answers if answer.status_code == 503} == {
        str(refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.002474")),
    }


@pytest.mark.parametrize("asset", ["ETH", "SOL"])
async def test_a_new_swap_waits_for_another_one_that_is_being_saved_on_either_network(stage: Stage, asset: str) -> None:
    fund(stage, "0.3")

    async with session(stage.database_url) as other:
        async with other.transaction():
            await other.execute("SELECT 1 FROM chain_state WHERE asset = $1 FOR UPDATE", asset)
            creating = asyncio.create_task(create(stage.client))
            await wait_until_blocked(other, creating)
            await other.execute(INSERT_LIKE_AN_OLDER_COPY, "fixed", Decimal("0.194"), Decimal(20))

        answer = await creating

    assert told(answer) == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.003917")


async def test_swaps_in_opposite_directions_at_once_do_not_block_each_other_for_good(stage: Stage) -> None:
    answers = await asyncio.gather(*(create(stage.client, **changes) for _ in range(6) for changes in ({}, SOL_TO_ETH)))

    assert [answer.status_code for answer in answers] == [201] * 12


async def test_no_lock_and_no_connection_is_held_while_the_balance_is_read(stage: Stage) -> None:
    async with server_and_network(stage, PATIENT_WITH_ONE_CONNECTION) as (client, network):

        async def use_everything() -> None:
            async with session(stage.database_url) as other, other.transaction():
                await other.execute("LOCK TABLE chain_state, swaps, payments IN ACCESS EXCLUSIVE MODE NOWAIT")

            assert (await client.get("/swaps/8f14e45f-ceea-467a-9b36-2a1b1c9d0e11")).status_code == 404

        network.before["balance"] = use_everything
        created = await create(client)
        stage.clock.advance(60)
        shown = await quoted(stage, client)

    assert (created.status_code, shown["shortage"]) == (201, None)
    assert network.calls == ["check_testnet", "balance", "balance", "balance"]


async def test_the_balance_for_the_form_is_read_once_a_minute_and_for_a_new_swap_every_time(stage: Stage) -> None:
    async with server_and_network(stage) as (client, network):
        network.after["balance"] = lambda: asyncio.sleep(0.05)
        stage.clock.advance(60)
        network.calls.clear()
        await asyncio.gather(*(quoted(stage, client) for _ in range(10)))
        stage.clock.advance(59)
        await quoted(stage, client)
        assert network.calls == ["balance"]

        stage.clock.advance(1)
        await quoted(stage, client)
        assert network.calls == ["balance"] * 2

        await create(client)
        await create(client)
        assert network.calls == ["balance"] * 4


async def test_a_new_swap_in_the_same_minute_lowers_the_maximum_in_the_form(stage: Stage) -> None:
    fund(stage, "0.4")
    before = await free_after_a_minute(stage)
    await stage.create()

    assert (before, (await quoted(stage))["maximum"]) == ("0.01855", "0.008556")


async def test_an_unreadable_balance_leaves_the_form_working_and_refuses_new_swaps(stage: Stage) -> None:
    async with server_and_network(stage) as (client, network):
        network.before["balance"] = provider_down
        stage.clock.advance(60)
        network.calls.clear()
        shown = [await quoted(stage, client) for _ in range(3)]
        assert [(quote["maximum"], quote["shortage"]) for quote in shown] == [("0.03125", None)] * 3
        assert network.calls == ["balance"]

        assert told(await create(client)) == refusal(503, "PROVIDER_DOWN", asset="SOL")
        assert await stage.column("SELECT count(*) FROM swaps") == [0]

        network.before.clear()
        fund(stage, "0.3")
        stage.clock.advance(60)
        assert (await quoted(stage, client))["maximum"] == "0.01391"


async def test_a_network_that_does_not_answer_about_the_balance_is_given_up_on(stage: Stage) -> None:
    async with server_and_network(stage, Config(database_url="", network_timeout_seconds=0.05)) as (client, network):
        network.before["balance"] = lambda: asyncio.sleep(3600)
        stage.clock.advance(60)

        async with asyncio.timeout(5):
            assert (await quoted(stage, client))["maximum"] == "0.03125"
            assert told(await create(client)) == refusal(503, "PROVIDER_DOWN", asset="SOL")


async def test_a_failed_read_keeps_the_last_known_balance_and_what_was_reserved_since_is_still_taken_off(stage: Stage) -> None:
    fund(stage, "0.4")

    async with server_and_network(stage) as (client, network):
        assert (await quoted(stage, client))["maximum"] == "0.01855"
        network.before["balance"] = provider_down
        await stage.create()
        assert told(await create(client)) == refusal(503, "PROVIDER_DOWN", asset="SOL")
        network.calls.clear()

        for minute in range(1, 4):
            stage.clock.advance(60)
            shown = [await quoted(stage, client, amount="0.01") for _ in range(3)]
            assert [(quote["maximum"], quote["shortage"]) for quote in shown] == [("0.008556", {"asset": "SOL", "maximum": "0.008556"})] * 3
            assert network.calls == ["balance"] * minute


async def test_a_slow_read_holds_no_quote_for_long_and_its_answer_is_shown_once_it_comes(stage: Stage) -> None:
    fund(stage, "0.4")
    answers = asyncio.Event()

    async with server_and_network(stage, IMPATIENT) as (client, network):
        await eventually(lambda: is_maximum(stage, client, "0.01855"))
        network.before["balance"] = wait_for(answers)
        network.calls.clear()
        fund(stage, "0.3")
        stage.clock.advance(60)

        async with asyncio.timeout(5):
            assert [(await quoted(stage, client))["maximum"] for _ in range(3)] == ["0.01855"] * 3

        answers.set()
        await eventually(lambda: is_maximum(stage, client, "0.01391"))
        assert network.calls == ["balance"]


async def test_while_one_quote_refreshes_the_balance_the_others_get_the_last_known_one_at_once(stage: Stage) -> None:
    fund(stage, "0.4")
    answers = asyncio.Event()

    async with server_and_network(stage, PATIENT) as (client, network):
        network.before["balance"] = wait_for(answers)
        network.calls.clear()
        fund(stage, "0.3")
        stage.clock.advance(60)
        refreshing = asyncio.create_task(quoted(stage, client))
        await eventually(lambda: asyncio.sleep(0, network.calls == ["balance"]))

        async with asyncio.timeout(5):
            others = await asyncio.gather(*(quoted(stage, client) for _ in range(5)))

        assert not refreshing.done()
        assert [quote["maximum"] for quote in others] == ["0.01855"] * 5

        answers.set()
        assert (await refreshing)["maximum"] == "0.01391"
        assert network.calls == ["balance"]


async def test_a_balance_that_was_never_read_holds_no_quote_for_long_and_the_read_ends_with_the_server(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])
    ended: list[str] = []

    async def hang() -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            ended.append("balance")

    network.before["balance"] = hang

    async with asyncio.timeout(15), server(stage, IMPATIENT, SOL=network) as client:
        assert [(await quoted(stage, client))["maximum"] for _ in range(3)] == ["0.03125"] * 3
        stage.clock.advance(60)
        await quoted(stage, client)
        assert (network.calls, ended) == (["check_testnet", "balance"], [])

    assert ended == ["balance"]


async def test_a_quote_that_comes_during_the_very_first_read_waits_for_it_briefly(stage: Stage) -> None:
    fund(stage, "0.4")
    network = InterferingNetwork(stage.networks["SOL"])
    answers = asyncio.Event()
    network.before["balance"] = wait_for(answers)

    async with server(stage, SOL=network) as client:
        waiting = asyncio.create_task(quoted(stage, client))
        await asyncio.sleep(0.2)
        answers.set()

        assert (await waiting)["maximum"] == "0.01855"
        assert network.calls == ["check_testnet", "balance"]


async def test_the_hint_agrees_with_a_refusal_and_the_balance_is_read_again_a_minute_after_it(stage: Stage) -> None:
    fund(stage, "0.4")

    async with server_and_network(stage) as (client, network):
        stage.clock.advance(30)
        fund(stage, "0.2")
        refused = told(await create(client))
        network.calls.clear()
        assert refused == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.009278")
        assert (await quoted(stage, client, amount="0.01"))["shortage"] == {"asset": "SOL", "maximum": "0.009278"}

        fund(stage, "0.3")
        stage.clock.advance(59)
        assert (await quoted(stage, client))["maximum"] == "0.009278"
        assert network.calls == []

        stage.clock.advance(1)
        assert (await quoted(stage, client))["maximum"] == "0.01391"
        assert network.calls == ["balance"]


@pytest.mark.parametrize(("late", "newer"), [("creation", "0.009278"), ("form", "0.004278")])
async def test_a_late_answer_does_not_replace_a_balance_asked_for_after_it(stage: Stage, late: str, newer: str) -> None:
    fund(stage, "0.4")
    answers = asyncio.Event()

    async with server_and_network(stage, IMPATIENT) as (client, network):

        async def ask(who: str) -> object:
            return await (create(client, amount="0.005") if who == "creation" else quoted(stage, client))

        async def come_late() -> None:
            network.after.clear()
            await answers.wait()

        await eventually(lambda: is_maximum(stage, client, "0.01855"))
        network.after["balance"] = come_late
        network.calls.clear()
        stage.clock.advance(60)
        older = asyncio.create_task(ask(late))
        await eventually(lambda: asyncio.sleep(0, network.calls == ["balance"]))

        fund(stage, "0.2")
        stage.clock.advance(1)
        await ask("form" if late == "creation" else "creation")
        await eventually(lambda: is_maximum(stage, client, newer))
        answers.set()
        await older
        await asyncio.sleep(0.1)

        assert (await quoted(stage, client))["maximum"] == "0.004278"


async def free_eth(stage: Stage) -> object:
    stage.clock.advance(60)

    return (await quoted(stage, deposit_asset="SOL", payout_asset="ETH"))["maximum"]


async def test_money_on_its_way_is_counted_at_every_moment_and_also_for_a_while_after_it_arrived(stage: Stage) -> None:
    fund(stage, "0.02", "ETH")
    seen = [await free_eth(stage)]

    async with stage.copy() as copy:
        swap = await stage.queue_payout(copy, **SOL_TO_ETH)
        seen.append(await free_eth(stage))
        await copy.pay_out("ETH")
        seen.append(await free_eth(stage))

        for _ in range(6):
            stage.networks["ETH"].mine()
            await copy.pay_out("ETH")
            seen.append(await free_eth(stage))

    assert await stage.status(swap) == "completed"
    assert seen == ["0.3711", *["0.2711"] * 7, "0.1792"]

    stage.clock.advance(MARGIN_SECONDS)
    assert await free_eth(stage) == "0.2792"


@pytest.mark.parametrize("kind", [TxKind.PENDING, TxKind.UNKNOWN])
async def test_a_failed_payout_that_can_still_go_through_is_counted_until_its_success_is_in_the_balance(stage: Stage, kind: TxKind) -> None:
    fund(stage, "0.02", "ETH")

    async with stage.copy() as copy:
        force(stage, await get_stuck(stage, copy, PAYOUT), kind)
        await copy.pay_out("ETH")
        stage.clock.advance(5 * MARGIN_SECONDS)
        assert (await stage.column("SELECT status FROM swaps"), await free_eth(stage)) == (["failed"], "0.2711")

        stage.networks["ETH"].forced_states.clear()

        for _ in range(5):
            stage.networks["ETH"].mine()
            await copy.pay_out("ETH")
            assert await free_eth(stage) == "0.2711"

        stage.networks["ETH"].mine()
        await copy.pay_out("ETH")
        stage.clock.advance(MARGIN_SECONDS - 60)
        assert await free_eth(stage) == "0.1792"
        assert await free_eth(stage) == "0.2792"


@pytest.mark.parametrize("kind", [TxKind.DEAD, TxKind.REVERTED])
async def test_a_failed_payout_is_free_again_once_its_transaction_can_no_longer_go_through(stage: Stage, kind: TxKind) -> None:
    fund(stage, "0.02", "ETH")

    async with stage.copy() as copy:
        tx_hash = await get_stuck(stage, copy, PAYOUT)
        assert await free_eth(stage) == "0.2711"

        force(stage, tx_hash, kind)
        await copy.pay_out("ETH")
        assert await free_eth(stage) == "0.3711"


async def test_a_payout_that_was_never_signed_is_free_again_once_it_fails(stage: Stage) -> None:
    fund(stage, "0.02", "ETH")

    async with breaking(stage, **{REFUND_ETH: RejectedError("no funds")}) as (_network, copy):
        await PAYOUT.queue(stage, copy)
        assert await free_eth(stage) == "0.2711"

        await wait_out(stage, copy, 60, 600, 3600)
        assert (await stage.column("SELECT status FROM swaps"), await free_eth(stage)) == (["failed"], "0.3711")


async def test_a_failed_refund_takes_nothing_from_the_payout_wallet(stage: Stage) -> None:
    fund(stage, "0.4")

    async with stage.copy() as copy:
        await get_stuck(stage, copy, REFUND)

    assert (await stage.column("SELECT status FROM swaps"), await free_after_a_minute(stage)) == (["failed"], "0.01855")


@pytest.mark.parametrize(("kind", "counts"), [(TxKind.PENDING, True), (TxKind.CONFIRMED, True), (TxKind.DEAD, False)])
async def test_a_failed_payout_counts_towards_the_day_unless_its_transaction_is_dead(stage: Stage, kind: TxKind, *, counts: bool) -> None:
    async with stage.copy() as copy, server(stage, with_limits(daily_payout_usd=Decimal(20))) as client:
        whole = await quoted(stage, client, deposit_asset="SOL", payout_asset="ETH")
        force(stage, await get_stuck(stage, copy, PAYOUT), kind)
        await copy.pay_out("ETH")
        stage.clock.advance(2 * MARGIN_SECONDS)
        left = await quoted(stage, client, deposit_asset="SOL", payout_asset="ETH")

    assert (left["maximum"] != whole["maximum"]) is counts


async def complete(stage: Stage, copy: Copy) -> None:
    await copy.pay_out()
    stage.networks["SOL"].mine()
    await copy.pay_out()


async def test_a_payout_confirmed_after_the_balance_was_read_is_still_taken_off_it(stage: Stage) -> None:
    fund(stage, "0.4")

    async with stage.copy() as copy, server_and_network(stage) as (client, network):
        first = await stage.queue_payout(copy)

        async def pay_out_meanwhile() -> None:
            network.after.clear()
            await complete(stage, copy)

        network.after["balance"] = pay_out_meanwhile
        answer = await create(client)

        assert await stage.status(first) == "completed"
        assert told(answer) == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.008556")


async def test_a_payout_confirmed_within_the_minute_is_taken_off_the_balance_the_form_remembers(stage: Stage) -> None:
    fund(stage, "0.4")

    async with stage.copy() as copy:
        await stage.queue_payout(copy)
        reserved = await free_after_a_minute(stage)
        await complete(stage, copy)

    assert (reserved, (await quoted(stage))["maximum"]) == ("0.008556", "0.008556")


@pytest.mark.parametrize("status", list(SwapStatus))
@pytest.mark.parametrize("rate_type", ["floating", "fixed"])
async def test_every_final_status_releases_the_reservation_and_no_other_does(stage: Stage, status: SwapStatus, rate_type: str) -> None:
    await stage.create(rate_type=rate_type)
    fund(stage, "0.4")
    await set_status(stage, status)
    released = "0.01855" if status in FINAL else {"floating": "0.008556", "fixed": "0.008659"}[rate_type]

    assert await free_after_a_minute(stage) == released


async def test_a_swap_that_ends_by_itself_releases_its_reservation(stage: Stage) -> None:
    swap = await stage.create()
    stage.deposit(swap)

    async with stage.copy() as copy:
        await stage.finish(copy)

    fund(stage, "0.594")
    assert await stage.status(swap) == "completed"
    assert await free_after_a_minute(stage) == "0.008556"

    stage.clock.advance(MARGIN_SECONDS)
    assert await free_after_a_minute(stage) == "0.01855"


async def payout_wallets(stage: Stage) -> list[Decimal]:
    return [await network.balance(network.payout_address()) for network in stage.networks.values()]


@pytest.mark.parametrize(("daily_usd", "maxima"), [(500, ("0.008556", "0.01855")), (20, ("0.002886", "0.01288"))])
@pytest.mark.parametrize(("received", "end"), [("0.5", "refunded"), ("0.0001", "failed")])
async def test_a_refund_keeps_the_reservation_until_its_deposit_is_confirmed_and_takes_nothing_from_the_payout_wallet(
    stage: Stage, received: str, end: str, daily_usd: int, maxima: tuple[str, str]
) -> None:
    reserved, released = maxima
    fund(stage, "0.4")
    before = await payout_wallets(stage)

    async with stage.copy() as copy, server(stage, with_limits(daily_payout_usd=Decimal(daily_usd))) as client:
        swap = await stage.create()
        stage.deposit(swap, received)

        for _ in range(6):
            await copy.work()
            assert (await stage.status(swap), (await quoted(stage, client))["maximum"]) == ("refunding", reserved)
            stage.networks["ETH"].mine()

        await copy.find_deposits()
        assert (await stage.status(swap), (await quoted(stage, client))["maximum"]) == ("refunding", released)

        await stage.finish(copy)
        stage.clock.advance(60)
        assert (await stage.status(swap), (await quoted(stage, client))["maximum"]) == (end, released)

    assert await payout_wallets(stage) == before


@pytest.mark.parametrize(("daily_usd", "maxima"), [(500, ("0.008556", "0.01855")), (20, ("0.002886", "0.01288"))])
async def test_the_reservation_lasts_through_every_replaced_deposit_and_ends_when_none_is_confirmed_in_time(
    stage: Stage, daily_usd: int, maxima: tuple[str, str]
) -> None:
    reserved, released = maxima
    fund(stage, "0.4")
    limits = replace(DEPOSIT_LIMITS, confirm_seconds=600, counted_silence_seconds=600)
    seen: list[tuple[object, object]] = []

    async with (
        stage.copy(Config(database_url="", deposit_limits=limits)) as copy,
        server(stage, with_limits(daily_payout_usd=Decimal(daily_usd))) as client,
    ):
        swap = await stage.create()

        for amount in ("0.5", "0.0102", "0.0098", "0.3"):
            tx_hash = stage.deposit(swap, amount)
            await copy.find_deposits()
            stage.networks["ETH"].forget(tx_hash)
            await copy.find_deposits()
            seen.append((await stage.status(swap), (await quoted(stage, client))["maximum"]))
            stage.clock.advance(60)

        stage.clock.advance(limits.confirm_seconds)
        await copy.find_deposits()
        seen.append((await stage.status(swap), (await quoted(stage, client))["maximum"]))

    assert seen[:4] == [("refunding", reserved), ("confirming", reserved), ("confirming", reserved), ("refunding", reserved)]
    assert seen[4] == ("failed", released)


async def test_a_further_deposit_that_is_confirmed_does_not_release_the_reservation(stage: Stage) -> None:
    fund(stage, "0.4")

    async with stage.copy() as copy:
        swap = await stage.create()

        for amount in ("0.5", "0.3"):
            stage.deposit(swap, amount)
            await copy.find_deposits()

    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE deposits SET state = 'confirmed' WHERE NOT is_main")

    assert await free_after_a_minute(stage) == "0.008556"


async def test_a_refund_of_a_late_deposit_needs_no_reservation(stage: Stage) -> None:
    fund(stage, "0.4")
    await stage.create()

    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE swaps SET status = 'refunding', reason = 'late_deposit'")

    assert await free_after_a_minute(stage) == "0.01855"


async def test_a_swap_that_expires_by_itself_releases_its_reservation(stage: Stage) -> None:
    fund(stage, "0.4")
    swap = await stage.create()
    reserved = await free_after_a_minute(stage)

    async with stage.copy() as copy:
        stage.clock.advance(DEADLINE_SECONDS)
        await copy.find_deposits()

    assert await stage.status(swap) == "expired"
    assert (reserved, await free_after_a_minute(stage)) == ("0.008556", "0.01855")


async def test_a_late_deposit_is_refunded_without_ever_reserving_its_payout_again(stage: Stage) -> None:
    fund(stage, "0.4")
    before = await payout_wallets(stage)
    swap = await stage.create()
    seen: list[tuple[object, object]] = []

    async with stage.copy() as copy:
        stage.clock.advance(DEADLINE_SECONDS)
        await copy.find_deposits()
        stage.deposit(swap)

        for _ in range(16):
            await copy.work()
            seen.append((await stage.status(swap), await free_after_a_minute(stage)))
            stage.networks["ETH"].mine()

    assert dict(seen) == {"refunding": "0.01855", "refunded": "0.01855"}
    assert len(set(seen)) == 2
    assert await payout_wallets(stage) == before


@pytest.mark.parametrize("daily_usd", [500, 20])
@pytest.mark.parametrize("received", ["0.01", "0.5"])
async def test_the_refund_of_a_further_deposit_is_no_payout(stage: Stage, received: str, daily_usd: int) -> None:
    fund(stage, "0.4")
    swap = await stage.create()
    stage.deposit(swap, received)

    async with stage.copy() as copy, server(stage, with_limits(daily_payout_usd=Decimal(daily_usd))) as client:
        await stage.finish(copy)
        stage.clock.advance(MARGIN_SECONDS + 60)
        before = (await payout_wallets(stage), (await quoted(stage, client))["maximum"])
        stage.deposit(swap, "0.3")

        for _ in range(16):
            await copy.work()
            stage.clock.advance(60)
            assert (await payout_wallets(stage), (await quoted(stage, client))["maximum"]) == before
            stage.networks["ETH"].mine()

    assert "0.2999" in stage.refunded(swap)


async def pay_out_unseen(stage: Stage, balance: str, changes: dict[str, str], lagging: InterferingNetwork) -> None:
    asset = changes["payout_asset"]
    fund(stage, balance, asset)
    lagging.outdated_balance = Decimal(balance)

    async with stage.copy() as copy:
        await stage.queue_payout(copy, **changes)
        await copy.pay_out(asset)
        stage.networks[asset].mine(6)
        await copy.pay_out(asset)

    assert await stage.column("SELECT status FROM swaps") == ["completed"]


@pytest.mark.parametrize(
    ("changes", "balance", "maximum"),
    [({"payout_asset": "SOL"}, "0.4", "0.008556"), (SOL_TO_ETH, "0.01", "0.08556")],
)
@pytest.mark.parametrize("seconds", [0, MARGIN_SECONDS, MARGIN_SECONDS + 1])
async def test_a_payout_a_lagging_node_has_not_seen_is_taken_off_its_balance_until_the_margin_has_passed(
    stage: Stage,
    seconds: float,
    changes: dict[str, str],
    balance: str,
    maximum: str,
) -> None:
    asset = changes["payout_asset"]
    network = InterferingNetwork(stage.networks[asset])
    await pay_out_unseen(stage, balance, changes, network)
    stage.clock.advance(seconds)

    async with server(stage, **{asset: network}) as client:
        answer = await create(client, **changes)

    if seconds > MARGIN_SECONDS:
        assert answer.status_code == 201
    else:
        assert told(answer) == refusal(503, "NO_LIQUIDITY", asset=asset, maximum=maximum)


async def test_a_payout_from_before_midnight_is_still_taken_off_after_it_but_not_from_the_new_day(stage: Stage) -> None:
    network = InterferingNetwork(stage.networks["SOL"])
    stage.clock.advance(11 * 3600 + 55 * 60)
    await pay_out_unseen(stage, "0.4", {"payout_asset": "SOL"}, network)
    stage.clock.advance(120)

    async with server(stage, with_limits(daily_payout_usd=Decimal(20)), SOL=network) as client:
        assert (await quoted(stage, client))["maximum"] == "0.008556"


async def test_two_server_copies_never_reserve_money_already_paid_out_when_one_asks_a_lagging_node(stage: Stage) -> None:
    lagging, current = InterferingNetwork(stage.networks["SOL"]), InterferingNetwork(stage.networks["SOL"])
    await pay_out_unseen(stage, "0.4", {"payout_asset": "SOL"}, lagging)

    async with server(stage, SOL=lagging) as old, server(stage, SOL=current) as new:
        lagging.after["balance"] = current.after["balance"] = meeting(4)
        answers = await asyncio.gather(*(create(client, amount="0.005") for client in (old, new) for _ in range(2)))

    real = await stage.networks["SOL"].balance(stage.networks["SOL"].payout_address())
    reserved = await stage.column("SELECT sum(reserved_amount) FROM swaps WHERE status = 'waiting_deposit'")
    assert sorted(answer.status_code for answer in answers) == [201, 503, 503, 503]
    assert (real, reserved) == (Decimal("0.20599"), [Decimal("0.097")])


async def test_a_floating_swap_whose_payout_grew_takes_its_actual_payout_from_the_free_funds_and_is_still_paid(stage: Stage) -> None:
    fund(stage, "0.4")
    swap = await stage.create()
    stage.deposit(swap)

    async with stage.copy() as copy:
        await copy.find_deposits()
        await stage.set_price("ETH", "3200")
        reserved = await free_after_a_minute(stage)
        stage.networks["ETH"].mine(6)
        await copy.find_deposits()
        assert (await stage.read(swap))["payout_amount"] == "0.388"

        grown = await quoted(stage)
        refused = await create(stage.client, amount="0.001")
        await stage.finish(copy)

    assert reserved == "0.004278"
    assert grown["shortage"] == {"asset": "SOL", "maximum": None}
    assert told(refused) == OUT_OF_SOL
    assert (await stage.status(swap), stage.paid_out(swap)) == ("completed", ["0.388"])


def with_limits(**changes: object) -> Config:
    return Config(database_url="", offer=replace(OFFER, **changes))


async def test_the_twenty_first_active_swap_on_a_network_is_refused_until_one_ends(stage: Stage) -> None:
    for _ in range(20):
        await stage.create(amount="0.00125")

    assert told(await create(stage.client, amount="0.00125")) == TOO_MANY
    assert (await create(stage.client, **SOL_TO_ETH)).status_code == 201

    async with session(stage.database_url) as owner:
        await owner.execute("UPDATE swaps SET status = 'refunding' WHERE deposit_index = 1")
        assert told(await create(stage.client, amount="0.00125")) == TOO_MANY
        await owner.execute("UPDATE swaps SET status = 'refunded' WHERE deposit_index = 1")

    assert (await create(stage.client, amount="0.00125")).status_code == 201


async def test_two_server_copies_do_not_go_over_the_limit_of_active_swaps(stage: Stage) -> None:
    networks = [InterferingNetwork(stage.networks["SOL"]) for _ in range(2)]
    config = with_limits(active_swaps=3)

    async with server(stage, config, SOL=networks[0]) as old, server(stage, config, SOL=networks[1]) as new:
        networks[0].after["balance"] = networks[1].after["balance"] = meeting(6)
        answers = await asyncio.gather(*(create(client) for client in (old, new) for _ in range(3)))

    assert sorted(answer.status_code for answer in answers) == [201] * 3 + [503] * 3
    assert [told(answer) for answer in answers if answer.status_code == 503] == [TOO_MANY] * 3


async def test_one_day_pays_out_at_most_500_dollars_of_a_coin(stage: Stage) -> None:
    for _ in range(10):
        await stage.create(amount="0.03125")

    await set_status(stage, "completed")

    assert await free_after_a_minute(stage) == "0.009664"
    assert told(await create(stage.client, amount="0.01")) == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.009664")
    assert (await create(stage.client, **SOL_TO_ETH)).status_code == 201


async def test_the_daily_limit_starts_again_at_midnight_utc(stage: Stage) -> None:
    async with server(stage, with_limits(daily_payout_usd=Decimal(20))) as client:
        stage.clock.advance(11 * 3600 + 55 * 60 + 59)
        assert (await create(client)).status_code == 201
        await set_status(stage, "completed")
        assert told(await create(client)) == refusal(503, "NO_LIQUIDITY", asset="SOL", maximum="0.002886")

        stage.clock.advance(1)
        assert (await create(client)).status_code == 201


@pytest.mark.parametrize(
    ("status", "maximum"), [("completed", "0.002886"), ("waiting_deposit", "0.002886"), ("expired", "0.01288"), ("refunded", "0.01288")]
)
async def test_only_a_payout_made_or_still_possible_counts_towards_the_day(stage: Stage, status: str, maximum: str) -> None:
    async with server(stage, with_limits(daily_payout_usd=Decimal(20))) as client:
        await create(client)
        await set_status(stage, status)

        assert (await quoted(stage, client))["maximum"] == maximum


@pytest.mark.parametrize(
    ("rate_type", "payout", "rate", "maximum"),
    [("floating", None, None, "0.008247"), ("fixed", Decimal("0.192"), Decimal(20), "0.008659")],
)
async def test_a_swap_from_an_older_copy_is_counted_too(
    stage: Stage,
    rate_type: str,
    payout: Decimal | None,
    rate: Decimal | None,
    maximum: str,
) -> None:
    fund(stage, "0.4")

    async with session(stage.database_url) as older_copy:
        await older_copy.execute(INSERT_LIKE_AN_OLDER_COPY, rate_type, payout, rate)

    assert await free_after_a_minute(stage) == maximum
