import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, override

import asyncpg
import pytest
from collecting import end_the_watch
from database_session import session
from failing_payments import HOUR, MINUTE, OTHER_ETH, BreakingNetwork, let_time_pass, wait_out
from interfering_network import CRASH_POINTS, InterferingNetwork, crash, meeting, provider_down, signing_together
from serving import eventually, health, outside_world
from swapping import GOOD_TOKEN, PAYOUT_SOL, SOL_TO_ETH, refusal, swapping, told
from test_unstick import local, unstuck

from cambista.chains.base import TEST_WALLET_INDEX, ProviderUnavailableError, RejectedError, Transfer, TxKind, TxState
from cambista.config import EXAMPLE_LIMITS, OFFER, Config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping

    from httpx import AsyncClient, Response
    from stage import Copy, Stage

    from cambista.chains.base import ChainAdapter, Cursor, Reading, SignedTx, WatchedAddresses

pytestmark = pytest.mark.anyio

DAY = 86400
WORKERS_NOT_STARTED_SECONDS = 3600
SERVER = Config(database_url="", workers_start_delay_seconds=WORKERS_NOT_STARTED_SECONDS)
MARGIN_SECONDS = SERVER.settled_payout_margin_seconds
AMOUNT = Decimal("0.00125")
MOST_PASSES = 40
USED_UP = refusal(429, "EXAMPLE_LIMIT")
KINDS = "SELECT kind FROM payments ORDER BY id"
EXAMPLE_STATUSES = "SELECT status FROM payments WHERE kind = 'example_deposit' ORDER BY id"
EXAMPLE_TRIES = "SELECT status || ' ' || attempts FROM payments WHERE kind = 'example_deposit' ORDER BY id"
NO_ANSWER = [ProviderUnavailableError("no answer"), TimeoutError(), ConnectionError("refused")]
EXAMPLES = "SELECT id FROM swaps WHERE is_example"
SENT_EXAMPLES = "SELECT tx_hash FROM payment_txs JOIN payments ON payments.id = payment_id WHERE kind = 'example_deposit'"
REVERSED = replace(EXAMPLE_LIMITS, deposit_asset="SOL", payout_asset="ETH")


def config(**changes: int) -> Config:
    return replace(SERVER, example=replace(EXAMPLE_LIMITS, **changes))


@dataclass(frozen=True)
class Examples:
    client: AsyncClient
    stage: Stage

    async def run(self, rate_type: str = "floating", token: str = GOOD_TOKEN, **extra: str) -> Response:
        return await self.client.post("/swaps/example", json={"rate_type": rate_type, "turnstile_token": token, **extra})

    async def told(self, token: str = GOOD_TOKEN) -> tuple[int, object]:
        return told(await self.run(token=token))

    async def status_of(self) -> int:
        return (await self.run()).status_code

    async def create(self, rate_type: str = "floating") -> dict[str, str]:
        answer = await self.run(rate_type)
        assert answer.status_code == 201, answer.text

        return answer.json()


@asynccontextmanager
async def examples(stage: Stage, settings: Config = SERVER, /, **networks: ChainAdapter) -> AsyncGenerator[Examples]:
    outside = replace(outside_world(), networks={**stage.networks, **networks}, clock=stage.clock)

    async with swapping(stage.database_url, outside=outside, config=settings) as client:
        yield Examples(client, stage)


def wallet_of_tests(stage: Stage, asset: str = "ETH") -> str:
    return stage.networks[asset].deposit_address(0)


def fund(stage: Stage, amount: Decimal, asset: str = "ETH") -> None:
    stage.networks[asset].test_funds = amount


def amounts(received: Mapping[str, Decimal]) -> list[str]:
    return [format(amount.normalize(), "f") for amount in received.values()]


async def work(stage: Stage, copy: Copy, swap: Mapping[str, str], end: str) -> None:
    for _ in range(MOST_PASSES):
        await copy.work()

        if await stage.status(swap) == end:
            return

        for network in stage.networks.values():
            network.mine()

    pytest.fail(f"The swap stayed {await stage.status(swap)}")


async def pay(stage: Stage) -> None:
    async with stage.copy() as copy:
        await copy.pay_out("ETH")


async def wait_out_the_hour(stage: Stage, copy: Copy) -> None:
    for _ in range(HOUR // MINUTE + 2):
        await copy.pay_out("ETH")
        stage.clock.advance(MINUTE)


@asynccontextmanager
async def one_of_two_places_used(stage: Stage) -> AsyncGenerator[Examples]:
    fund(stage, (AMOUNT + stage.networks["ETH"].fee) * 2)

    async with examples(stage) as demo:
        await demo.create()

        yield demo


@asynccontextmanager
async def noted(stage: Stage) -> AsyncGenerator[tuple[Examples, Copy, NotedOrder]]:
    eth = NotedOrder(stage.networks["ETH"])

    async with examples(stage) as demo, stage.copy(ETH=eth) as copy:
        yield demo, copy, eth


async def refuse_to_sign() -> None:
    message = "the node refuses the transaction"
    raise RejectedError(message)


async def fail_the_signing(stage: Stage) -> None:
    async with stage.copy() as copy:
        for wait in (0, MINUTE, 10 * MINUTE, HOUR):
            stage.clock.advance(wait)
            await copy.pay_out("ETH")


@pytest.mark.both_modes
@pytest.mark.parametrize("rate_type", ["floating", "fixed"])
async def test_an_example_runs_from_the_click_to_the_payout_and_the_collection(stage: Stage, rate_type: str) -> None:
    eth, sol = stage.networks["ETH"], stage.networks["SOL"]
    fund(stage, AMOUNT * 3)

    async with examples(stage) as demo, stage.copy() as copy:
        swap = await demo.create(rate_type)

        assert (swap["deposit_asset"], swap["payout_asset"], swap["rate_type"], swap["status"]) == ("ETH", "SOL", rate_type, "waiting_deposit")
        assert (swap["is_example"], swap["deposit_amount"], swap["payout_address"]) == (True, str(AMOUNT), wallet_of_tests(stage, "SOL"))
        assert await stage.column("SELECT refund_address FROM swaps") == [wallet_of_tests(stage)]

        await work(stage, copy, swap, "completed")

        assert amounts(eth.received(swap["deposit_address"])) == [str(AMOUNT)]
        assert eth.held(wallet_of_tests(stage)) < AMOUNT * 2
        assert amounts(sol.received(wallet_of_tests(stage, "SOL"))) == amounts({"": Decimal(str((await stage.read(swap))["payout_amount"]))})

        payouts_before = eth.held(eth.payout_address())
        await end_the_watch(stage, copy)
        await stage.finish(copy)

    assert await stage.column(KINDS) == ["example_deposit", "payout", "sweep"]
    assert eth.held(eth.payout_address()) > payouts_before
    seen = [line.split()[0] for line in await stage.log(swap)]
    assert [name for name in seen if name != "confirmations"] == [
        "swap_created",
        "waiting_for_deposit",
        "deposit_detected",
        "deposit_confirmed",
        "rate_set",
        "payout_sent",
        "payout_confirmed",
        "swap_completed",
    ]


@pytest.mark.both_modes
async def test_an_example_of_another_pair_finds_its_deposit_too(stage: Stage) -> None:
    fund(stage, Decimal("0.1"), "SOL")

    async with examples(stage, replace(SERVER, example=REVERSED)) as demo, stage.copy() as copy:
        swap = await demo.create()
        await work(stage, copy, swap, "completed")

    assert amounts(stage.networks["SOL"].received(swap["deposit_address"])) == ["0.025"]


async def test_the_form_is_told_the_amount_the_addresses_and_the_payout_without_a_balance_of_the_test_wallet(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with examples(stage, ETH=eth) as demo:
        answer = await demo.client.get("/swaps/example", params={"rate_type": "fixed"})

    assert told(answer) == (
        200,
        {
            "deposit_asset": "ETH",
            "payout_asset": "SOL",
            "deposit_amount": str(AMOUNT),
            "payout_amount": "0.024",
            "usd": "2",
            "payout_address": wallet_of_tests(stage, "SOL"),
            "refund_address": wallet_of_tests(stage),
            "shortage": False,
            "down_network": None,
        },
    )
    assert "balance" not in eth.calls


async def test_the_amount_is_worth_2_usd_at_the_current_price(stage: Stage) -> None:
    async with examples(stage) as demo:
        await stage.set_price("ETH", "3000")
        offered = (await demo.client.get("/swaps/example", params={"rate_type": "floating"})).json()
        swap = await demo.create()

    assert offered["deposit_amount"] == swap["deposit_amount"] == "0.0006667"


async def test_the_form_learns_that_a_network_of_the_example_is_down(stage: Stage) -> None:
    async with examples(stage) as demo:
        async with session(stage.database_url) as owner:
            await owner.execute("UPDATE chain_state SET silent_since = now(), down_since = now() WHERE asset = 'SOL'")

        offered = (await demo.client.get("/swaps/example", params={"rate_type": "floating"})).json()

        assert offered["down_network"] == "SOL"
        assert await demo.told(token="bad-token") == refusal(503, "PROVIDER_DOWN", asset="SOL")  # noqa: S106 - a refused token

    assert await stage.column(EXAMPLES) == []


async def test_only_the_rate_type_is_taken_from_the_request(stage: Stage) -> None:
    async with examples(stage) as demo:
        extra = {"amount": "0.5", "deposit_asset": "SOL", "payout_address": PAYOUT_SOL, "refund_address": OTHER_ETH}
        swap = (await demo.run("fixed", **extra)).json()

    assert (swap["rate_type"], swap["deposit_asset"], swap["deposit_amount"]) == ("fixed", "ETH", str(AMOUNT))
    assert swap["payout_address"] == wallet_of_tests(stage, "SOL")
    assert await stage.column("SELECT refund_address FROM swaps") == [wallet_of_tests(stage)]
    assert await stage.column("SELECT to_address FROM payments") == [swap["deposit_address"]]


async def test_a_failed_bot_check_costs_no_request_to_a_network(stage: Stage) -> None:
    networks = {asset: InterferingNetwork(stage.networks[asset]) for asset in ("ETH", "SOL")}

    async with examples(stage, ETH=networks["ETH"], SOL=networks["SOL"]) as demo:
        for network in networks.values():
            network.calls.clear()

        assert await demo.told(token="bad-token") == refusal(403, "BOT_CHECK")  # noqa: S106 - a refused token

    assert [networks["ETH"].calls, networks["SOL"].calls] == [[], []]
    assert await stage.column(EXAMPLES) == []


@pytest.mark.parametrize("call", ["balance", "transfer_fee"])
async def test_a_provider_that_does_not_answer_refuses_the_example_and_saves_nothing(stage: Stage, call: str) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with examples(stage, ETH=eth) as demo:
        eth.before[call] = provider_down

        assert await demo.told() == refusal(503, "PROVIDER_DOWN", asset="ETH")

    assert await stage.column(EXAMPLES) == []


async def test_50_examples_a_day_are_run_for_everyone_and_the_next_day_starts_anew(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with examples(stage, ETH=eth) as demo:
        await demo.create()

        async with session(stage.database_url) as owner:
            columns = await owner.fetchval(
                """
                SELECT string_agg(column_name, ', ') FROM information_schema.columns
                WHERE table_name = 'swaps' AND column_name NOT IN ('id', 'deposit_index', 'deposit_address', 'status')
                """
            )
            await owner.execute(
                f"""
                INSERT INTO swaps (id, deposit_index, deposit_address, status, {columns})
                SELECT gen_random_uuid(), 1000 + number, 'copy-' || number, 'completed', {columns} FROM swaps, generate_series(1, 48) AS number
                """  # noqa: S608 - column names from the database
            )

        assert await demo.status_of() == 201
        eth.calls.clear()

        assert await demo.told() == USED_UP
        assert eth.calls == []
        stage.clock.advance(DAY)

        assert await demo.status_of() == 201


async def test_a_day_of_examples_ends_at_midnight_utc(stage: Stage) -> None:
    async with examples(stage, config(daily=1)) as demo:
        await demo.create()
        stage.clock.now = stage.clock.now.replace(hour=23, minute=59, second=59)

        assert await demo.told() == USED_UP

        stage.clock.advance(1)

        assert await demo.status_of() == 201


async def test_an_example_whose_deposit_failed_still_counts(stage: Stage) -> None:
    async with examples(stage, config(daily=1)) as demo:
        swap = await demo.create()
        fund(stage, Decimal(0))
        await fail_the_signing(stage)

        assert await stage.status(swap) == "failed"
        fund(stage, Decimal(100))
        assert await demo.told() == USED_UP


@pytest.mark.parametrize("copies", [1, 2])
@pytest.mark.parametrize("room", ["for one in the limit", "for one in the test wallet"])
async def test_two_examples_at_once_for_the_last_place_give_one(stage: Stage, room: str, copies: int) -> None:
    settings = config(daily=1) if room == "for one in the limit" else SERVER

    if room == "for one in the test wallet":
        fund(stage, AMOUNT + stage.networks["ETH"].fee)

    eth = InterferingNetwork(stage.networks["ETH"])
    eth.after["balance"] = meeting(2)

    async with examples(stage, settings, ETH=eth) as first, examples(stage, settings, ETH=eth) as other:
        both = [first, other if copies == 2 else first]
        answers = await asyncio.gather(both[0].told(), both[1].told())

    assert sorted(status for status, _ in answers) == [201, 429]
    assert [answer for answer in answers if answer[0] == 429] == [USED_UP]
    assert len(await stage.column(EXAMPLES)) == 1
    assert await stage.column(KINDS) == ["example_deposit"]


@pytest.mark.parametrize(("short_by", "second"), [("0", 201), ("0.000000000000000001", 429)])
async def test_an_open_deposit_is_taken_off_the_test_wallet_together_with_its_fee(stage: Stage, short_by: str, second: int) -> None:
    fund(stage, (AMOUNT + stage.networks["ETH"].fee) * 2 - Decimal(short_by))

    async with examples(stage) as demo:
        assert [await demo.status_of(), await demo.status_of()] == [201, second]


async def test_a_network_that_refuses_to_tell_the_fee_refuses_the_example_as_used_up(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with examples(stage, ETH=eth) as demo:
        eth.before["transfer_fee"] = refuse_to_sign

        assert await demo.told() == USED_UP

    assert await stage.column(EXAMPLES) == []


@pytest.mark.parametrize(("short_by", "status"), [("0", 201), ("0.000000000000000001", 429)])
async def test_the_test_wallet_has_to_cover_the_amount_and_the_fee(stage: Stage, short_by: str, status: int) -> None:
    fund(stage, AMOUNT + stage.networks["ETH"].fee - Decimal(short_by))

    async with examples(stage) as demo:
        assert await demo.status_of() == status


async def test_open_deposits_are_taken_off_the_test_wallet(stage: Stage) -> None:
    fund(stage, (AMOUNT + stage.networks["ETH"].fee) * 2)

    async with examples(stage) as demo:
        assert [await demo.status_of(), await demo.status_of()] == [201, 201]
        assert await demo.told() == USED_UP
        await pay(stage)

        assert await demo.told() == USED_UP


async def test_a_confirmed_deposit_stays_taken_off_until_the_balance_surely_shows_it(stage: Stage) -> None:
    async with one_of_two_places_used(stage) as demo:
        await pay(stage)
        stage.networks["ETH"].mine(6)
        await pay(stage)
        assert await stage.column(EXAMPLE_STATUSES) == ["confirmed"]

        stage.clock.advance(MARGIN_SECONDS)
        assert await demo.told() == USED_UP

        stage.clock.advance(1)
        assert await demo.status_of() == 201


async def test_a_failed_deposit_whose_transaction_may_still_go_through_stays_taken_off(stage: Stage) -> None:
    async with one_of_two_places_used(stage) as demo:
        async with stage.copy() as copy:
            await wait_out_the_hour(stage, copy)

        assert await stage.column(EXAMPLE_STATUSES) == ["failed"]
        assert await demo.status_of() == 201
        assert await demo.told() == USED_UP


async def test_a_refused_example_uses_up_no_deposit_index(stage: Stage) -> None:
    fund(stage, Decimal("0.001"))

    async with examples(stage) as demo:
        assert await demo.told() == USED_UP

    assert (await stage.create())["deposit_address"] == "memory-eth-1"


async def test_other_swaps_do_not_count_among_the_examples_of_a_day(stage: Stage) -> None:
    await stage.create()

    async with examples(stage, config(daily=1)) as demo:
        assert await demo.status_of() == 201


async def test_a_deposit_waiting_for_a_retry_stays_taken_off(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])
    eth.before["sign"] = refuse_to_sign

    async with one_of_two_places_used(stage) as demo:
        async with stage.copy(ETH=eth) as copy:
            await copy.pay_out("ETH")

        assert await stage.column(EXAMPLE_STATUSES) == ["retry_wait"]
        assert await demo.status_of() == 201
        assert await demo.told() == USED_UP


async def test_the_payout_is_reserved_as_in_any_swap_and_the_swap_limit_counts(stage: Stage) -> None:
    offer = replace(OFFER, active_swaps=1)

    async with examples(stage, replace(SERVER, offer=offer)) as demo:
        await demo.create()

        assert await demo.told() == refusal(503, "SWAP_LIMIT")

    stage.networks["SOL"].funds = Decimal("0.03")

    async with examples(stage) as demo:
        assert await demo.told() == refusal(503, "NO_LIQUIDITY", asset="SOL")


async def test_a_crash_while_saving_an_example_leaves_no_swap_and_no_payment(stage: Stage) -> None:
    async with examples(stage, config(daily=1)) as demo:
        async with stage.crash_on_writing("payments"):
            with pytest.raises(asyncpg.RaiseError):
                await demo.run()

        assert await stage.column(EXAMPLES) == []
        assert await demo.status_of() == 201


async def assert_deposited_once_and_paid_out(stage: Stage, swap: Mapping[str, str]) -> None:
    assert amounts(stage.networks["ETH"].received(swap["deposit_address"])) == [str(AMOUNT)]
    assert await stage.column(KINDS) == ["example_deposit", "payout"]


@pytest.mark.both_modes
@pytest.mark.parametrize(("moment", "call"), CRASH_POINTS)
async def test_a_crash_at_any_step_of_sending_deposits_once(stage: Stage, moment: str, call: str) -> None:
    async with examples(stage) as demo:
        swap = await demo.create()
        eth = InterferingNetwork(stage.networks["ETH"])
        getattr(eth, moment)[call] = crash
        await stage.crash_and_restart(eth)

    await assert_deposited_once_and_paid_out(stage, swap)


@pytest.mark.both_modes
async def test_two_copies_that_sign_an_example_deposit_at_once_send_it_once(stage: Stage) -> None:
    async with examples(stage) as demo:
        swap = await demo.create()
        await stage.work_in_two_copies(signing_together(stage.networks["ETH"]))

    await assert_deposited_once_and_paid_out(stage, swap)


@pytest.mark.local_only
async def test_the_owner_replaces_a_stuck_example_deposit_with_the_index_of_the_test_wallet(stage: Stage) -> None:
    async with examples(stage) as demo, stage.copy() as copy:
        swap = await demo.create()
        await copy.pay_out("ETH")
        [stuck] = await stage.tx_hashes()

        await wait_out_the_hour(stage, copy)

        assert await health(demo.client) == (200, "DEGRADED: QUEUE_STUCK ETH")
        ethereum = local(stage.networks)
        sent = await unstuck(ethereum, str(stuck), TEST_WALLET_INDEX)
        await work(stage, copy, swap, "completed")

        assert await health(demo.client) == (200, "OK")

    assert list(ethereum.received(swap["deposit_address"])) == [sent.tx.tx_hash]


class NotedOrder(InterferingNetwork):
    def __init__(self, network: ChainAdapter) -> None:
        super().__init__(network)
        self.transfers: list[Transfer] = []

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        self.transfers.append(transfer)

        return await super().sign(transfer)


@pytest.mark.both_modes
async def test_the_test_wallet_and_the_payout_wallet_count_their_transactions_apart(stage: Stage) -> None:
    async with noted(stage) as (demo, copy, eth):
        await work(stage, copy, await demo.create(), "completed")
        await work(stage, copy, await stage.queue_payout(copy, **SOL_TO_ETH), "completed")
        await work(stage, copy, await demo.create(), "completed")

    sent_from = [(transfer.from_index, transfer.after is None) for transfer in eth.transfers if transfer.from_index in {None, 0}]
    assert sent_from == [(0, True), (None, True), (0, False)]


async def test_a_stuck_example_deposit_holds_back_nothing_but_the_next_example(stage: Stage) -> None:
    async with noted(stage) as (demo, copy, eth):
        refunded = await stage.queue_refund(copy)
        await demo.create()
        await demo.create()
        await copy.pay_out("ETH")
        await copy.pay_out("ETH")
        await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("ETH")
        [index] = await stage.column(f"SELECT deposit_index FROM swaps WHERE id = '{refunded['id']}'")  # noqa: S608 - an id from the server

    assert [transfer.from_index for transfer in eth.transfers] == [index, 0, None]


async def test_a_pass_tries_one_example_deposit_also_when_it_is_refused(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with examples(stage) as demo, stage.copy(ETH=eth) as copy:
        await demo.create()
        await demo.create()
        await stage.queue_payout(copy, **SOL_TO_ETH)
        eth.before["sign"] = refuse_to_sign
        await copy.pay_out("ETH")

    assert len(eth.receivers) == 2
    assert await stage.column("SELECT attempts FROM payments ORDER BY id") == [1, 0, 1]


async def test_a_pending_payout_does_not_hold_back_an_example_deposit(stage: Stage) -> None:
    async with noted(stage) as (demo, copy, eth):
        await stage.queue_payout(copy, **SOL_TO_ETH)
        await copy.pay_out("ETH")
        await demo.create()
        await copy.pay_out("ETH")

    assert [(transfer.from_index, transfer.after) for transfer in eth.transfers] == [(None, None), (0, None)]


@pytest.mark.both_modes
async def test_a_deposit_that_cannot_be_signed_fails_the_swap_after_three_retries(stage: Stage) -> None:
    async with examples(stage) as demo:
        swap = await demo.create()
        fund(stage, Decimal(0))
        await fail_the_signing(stage)

        read = await stage.read(swap)

        assert (read["status"], read["reason"], read["received_amount"], read["confirmations"]) == ("failed", "payment_failed", None, None)
        assert await stage.log(swap) == [
            "swap_created",
            "waiting_for_deposit ETH",
            "payout_retrying 1 deposit 3",
            "payout_retrying 2 deposit 3",
            "payout_retrying 3 deposit 3",
            "error deposit payment_failed",
        ]
        assert await stage.column("SELECT status FROM payments") == ["failed"]
        assert await stage.column("SELECT id FROM payments WHERE kind <> 'example_deposit'") == []


@pytest.mark.parametrize("kind", [TxKind.REVERTED, TxKind.DEAD])
async def test_a_deposit_that_the_network_gave_up_fails_the_swap_and_frees_the_payout(stage: Stage, kind: TxKind) -> None:
    stage.networks["SOL"].funds = Decimal("0.03")

    async with examples(stage) as demo:
        swap = await demo.create()
        assert (await demo.told())[0] == 503
        await pay(stage)
        stage.networks["ETH"].forced_states[str((await stage.tx_hashes())[0])] = TxState(kind)
        await pay(stage)

        assert await stage.status(swap) == "failed"
        assert await demo.status_of() == 201


async def test_a_deposit_given_up_after_somebody_else_paid_leaves_the_swap_to_that_deposit(stage: Stage) -> None:
    async with examples(stage) as demo:
        swap = await demo.create()
        await pay(stage)
        [ours] = await stage.tx_hashes()
        stage.deposit(swap)

        async with stage.copy() as copy:
            await copy.find_deposits()

        stage.networks["ETH"].forced_states[str(ours)] = TxState(TxKind.DEAD)
        await pay(stage)

        assert await stage.column(EXAMPLE_STATUSES) == ["failed"]
        assert await stage.status(swap) == "confirming"


@pytest.mark.both_modes
async def test_a_deposit_that_is_late_keeps_the_swap_waiting_and_goes_back_to_the_test_wallet_after_it_expired(stage: Stage) -> None:
    eth = stage.networks["ETH"]

    async with examples(stage) as demo:
        swap = await demo.create()
        await pay(stage)

        async with stage.copy() as copy:
            await wait_out_the_hour(stage, copy)

            assert await stage.column(EXAMPLE_STATUSES) == ["failed"]
            assert await stage.status(swap) == "waiting_deposit"

            [ours] = await stage.tx_hashes()
            eth.forget(str(ours))
            stage.clock.advance(HOUR)
            await copy.find_deposits()
            assert await stage.status(swap) == "expired"

            eth.bring_back(str(ours))
            eth.mine(6)
            before = eth.held(wallet_of_tests(stage))
            await work(stage, copy, swap, "refunded")

    assert eth.held(wallet_of_tests(stage)) > before


class PaidDuringTheRead(InterferingNetwork):
    def __init__(self, network: ChainAdapter, after_reading: Callable[[], Awaitable[None]]) -> None:
        super().__init__(network)
        self._after_reading = after_reading

    @override
    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        reading = await super().find_deposits(addresses, cursor)
        await self._after_reading()

        return reading


async def test_a_deposit_read_just_before_the_swap_failed_is_recorded_as_not_returned(stage: Stage) -> None:
    async with examples(stage) as demo:
        swap = await demo.create()
        await pay(stage)
        stage.networks["ETH"].mine()

        async def give_up() -> None:
            stage.networks["ETH"].forced_states[str((await stage.tx_hashes())[0])] = TxState(TxKind.REVERTED)
            await pay(stage)

        async with stage.copy(ETH=PaidDuringTheRead(stage.networks["ETH"], give_up)) as copy:
            await copy.find_deposits()

        assert await stage.status(swap) == "failed"
        assert (await stage.log(swap))[-1] == f"deposit_detected {AMOUNT} ETH no"
        assert await stage.column("SELECT is_main FROM deposits") == [False]
        assert (await stage.read(swap))["received_amount"] is None


@pytest.mark.both_modes
async def test_a_stranger_who_pays_the_wrong_amount_first_is_refunded_to_the_test_wallet(stage: Stage) -> None:
    eth = stage.networks["ETH"]

    async with examples(stage) as demo:
        swap = await demo.create()
        stage.deposit(swap, "0.01")
        eth.mine(6)
        before = eth.held(wallet_of_tests(stage))

        async with stage.copy() as copy:
            await copy.find_deposits()
            await work(stage, copy, swap, "refunded")

    assert amounts(eth.received(swap["deposit_address"])) == ["0.01"]
    assert eth.held(wallet_of_tests(stage)) > before
    assert await stage.column(SENT_EXAMPLES) == []


async def test_a_deposit_is_not_sent_for_a_swap_that_somebody_else_paid(stage: Stage) -> None:
    fund(stage, AMOUNT + stage.networks["ETH"].fee)

    async with examples(stage) as demo:
        swap = await demo.create()
        stage.deposit(swap)
        stage.networks["ETH"].mine(6)

        async with stage.copy() as copy:
            await copy.find_deposits()
            await work(stage, copy, swap, "completed")

        assert amounts(stage.networks["ETH"].received(swap["deposit_address"])) == [str(AMOUNT)]
        assert await demo.status_of() == 201


async def test_no_deposit_is_sent_for_a_swap_that_expired(stage: Stage) -> None:
    async with examples(stage) as demo:
        swap = await demo.create()
        stage.clock.advance(SERVER.deposit_window_seconds)

        async with stage.copy() as copy:
            await copy.find_deposits()
            assert await stage.status(swap) == "expired"
            await copy.pay_out("ETH")

    assert await stage.tx_hashes() == []


async def test_a_stuck_example_deposit_is_reported_until_it_is_settled(stage: Stage) -> None:
    async with examples(stage) as demo:
        await demo.create()
        await pay(stage)

        async with stage.copy() as copy:
            await wait_out_the_hour(stage, copy)

        async def is_reported() -> bool:
            return await health(demo.client) == (200, "DEGRADED: QUEUE_STUCK ETH")

        await eventually(is_reported)
        await demo.create()
        await pay(stage)

        assert len(await stage.tx_hashes()) == 1
        stage.networks["ETH"].mine(6)
        await pay(stage)
        await pay(stage)

        assert len(await stage.tx_hashes()) == 2


async def test_the_solana_adapter_is_not_told_that_the_deposit_is_a_payment_of_the_address(stage: Stage) -> None:
    class Listening(InterferingNetwork):
        def __init__(self, network: ChainAdapter) -> None:
            super().__init__(network)
            self.ours: set[str] = set()

        @override
        async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
            for sent in (await addresses.payments()).values():
                self.ours.update(sent)

            return await super().find_deposits(addresses, cursor)

    sol = Listening(stage.networks["SOL"])

    async with examples(stage, replace(SERVER, example=REVERSED)) as demo:
        await demo.create()

        async with stage.copy(SOL=sol) as copy:
            await copy.pay_out("SOL")
            await copy.find_deposits("SOL")

    assert sol.ours == set()


async def test_an_example_reserves_nothing_in_the_wallet_of_the_deposit(stage: Stage) -> None:
    stage.networks["ETH"].funds = Decimal("0.01")
    params = {"deposit_asset": "SOL", "payout_asset": "ETH", "rate_type": "floating"}

    async with examples(stage) as demo:
        quoted = (await demo.client.get("/quote", params=params)).json()
        await demo.create()
        stage.clock.advance(60)

        assert (await demo.client.get("/quote", params=params)).json()["maximum"] == quoted["maximum"]


@pytest.mark.parametrize("error", NO_ANSWER, ids=repr)
async def test_a_deposit_that_gets_no_answer_uses_up_its_attempts_and_holds_back_no_other_example(stage: Stage, error: Exception) -> None:
    eth = stage.networks["ETH"]
    network = BreakingNetwork(eth)

    async with examples(stage) as demo, stage.copy(ETH=network) as copy:
        first, second = await demo.create(), await demo.create()
        network.broken[first["deposit_address"]] = error
        await copy.pay_out("ETH")
        await copy.pay_out("ETH")

        assert await stage.column(EXAMPLE_TRIES) == ["retry_wait 1", "sent 0"]

        eth.mine(6)
        await let_time_pass(stage, copy, 2 * HOUR)

    assert await stage.column(EXAMPLE_TRIES) == ["failed 3", "confirmed 0"]
    assert (await stage.status(first), await stage.status(second)) == ("failed", "waiting_deposit")
    assert amounts(eth.received(second["deposit_address"])) == [str(AMOUNT)]
    assert eth.received(first["deposit_address"]) == {}


async def test_an_outage_uses_up_no_attempts_of_an_example_deposit(stage: Stage) -> None:
    network = BreakingNetwork(stage.networks["ETH"])

    async with examples(stage) as demo, stage.copy(ETH=network) as copy:
        swap = await demo.create()
        network.go_down()
        await let_time_pass(stage, copy, 5 * HOUR, step=5 * MINUTE)

        assert await stage.column(EXAMPLE_TRIES) == ["queued 0"]
        assert await stage.status(swap) == "waiting_deposit"

        network.come_back()
        await copy.pay_out("ETH")

    assert amounts(stage.networks["ETH"].received(swap["deposit_address"])) == [str(AMOUNT)]


async def test_a_last_try_without_an_answer_does_not_fail_a_deposit_that_another_copy_sent(stage: Stage) -> None:
    refusing, slow = BreakingNetwork(stage.networks["ETH"]), InterferingNetwork(stage.networks["ETH"])

    async with examples(stage) as demo, stage.copy(ETH=refusing) as other, stage.copy(ETH=slow) as copy:
        swap = await demo.create()
        refusing.broken[swap["deposit_address"]] = RejectedError("the node refuses the transaction")
        await wait_out(stage, other, MINUTE, 10 * MINUTE)
        stage.clock.advance(HOUR)
        refusing.broken.clear()

        async def send_elsewhere_and_lose_the_answer() -> None:
            await other.pay_out("ETH")
            await provider_down()

        slow.before["sign"] = send_elsewhere_and_lose_the_answer
        await copy.pay_out("ETH")

    assert slow.calls == ["sign", "check_testnet"]
    assert await stage.column(EXAMPLE_TRIES) == ["sent 3"]
    assert await stage.status(swap) == "waiting_deposit"
    assert len(await stage.tx_hashes()) == 1
