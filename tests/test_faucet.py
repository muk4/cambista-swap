import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING

import asyncpg
import pytest
from bitcoin_switch import WITH_BITCOIN, WITHOUT_BITCOIN
from database_session import session
from failing_payments import HOUR, MINUTE, OTHER_ETH, THIRD_ETH
from interfering_network import Crash, InterferingNetwork, crash, meeting, provider_down, signing_together
from local_ethereum import DEPOSIT_SEED
from serving import eventually, health, outside_world
from swapping import ETH_TO_BTC, GOOD_TOKEN, PAYOUT_SOL, SOL_TO_ETH, SOME_BTC, create, refusal, swapping, told

from cambista.chains.base import TxKind, TxState
from cambista.chains.btc.keys import BitcoinKeys
from cambista.config import FAUCET_LIMITS, OFFER, PAYMENT_LIMITS, Config
from cambista.domain.faucet import faucet_amount

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from httpx import AsyncClient, Response
    from stage import Stage

    from cambista.chains.base import ChainAdapter

pytestmark = pytest.mark.anyio

NEVER_SECONDS = 3600
DAY = FAUCET_LIMITS.claim_window_seconds
MARGIN_SECONDS = Config(database_url="").settled_payout_margin_seconds
ADDRESSES = {"ETH": OTHER_ETH, "SOL": "5F86TNSTre3CYwZd1wELsGQGhqG2HkN3d8zxhbyBSnzm", "BTC": SOME_BTC}
IP = "203.0.113.1"
OTHER_IP = "203.0.113.2"
THIRD_IP = "203.0.113.3"
IP_HEADER = "CF-Connecting-IP"
AMOUNTS = {"ETH": "0.00625", "SOL": "0.125", "BTC": "0.0002"}
BECH32 = "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4"
SERVER = Config(
    database_url="",
    workers_start_delay_seconds=NEVER_SECONDS,
    client_address_header=IP_HEADER,
    faucet=replace(FAUCET_LIMITS, answer_wait_seconds=0),
)
WAITING = replace(SERVER, faucet=replace(FAUCET_LIMITS, answer_wait_seconds=30, check_seconds=0.01))
WITH_BTC = replace(SERVER, offer=WITH_BITCOIN)
LIMIT = refusal(429, "FAUCET_LIMIT")
EMPTY = refusal(503, "FAUCET_EMPTY")
CLAIMS = "SELECT ip FROM faucet_claims ORDER BY ip"
STATUSES = "SELECT status FROM payments WHERE kind = 'faucet' ORDER BY id"


@dataclass(frozen=True)
class Claims:
    client: AsyncClient
    stage: Stage

    async def claim(self, asset: str = "ETH", address: str = "", ip: str = IP, token: str = GOOD_TOKEN) -> Response:
        body = {"asset": asset, "address": address or ADDRESSES.get(asset, OTHER_ETH), "turnstile_token": token}

        return await self.client.post("/faucet", json=body, headers={IP_HEADER: ip})

    async def told(self, asset: str = "ETH", address: str = "", ip: str = IP, token: str = GOOD_TOKEN) -> tuple[int, object]:
        return told(await self.claim(asset, address, ip, token))

    async def status_of(self, asset: str = "ETH", address: str = "", ip: str = IP) -> int:
        return (await self.claim(asset, address, ip)).status_code


@asynccontextmanager
async def faucet(stage: Stage, config: Config = SERVER, /, **networks: ChainAdapter) -> AsyncGenerator[Claims]:
    outside = replace(outside_world(), networks={**stage.networks, **networks}, clock=stage.clock)

    async with swapping(stage.database_url, outside=outside, config=config) as client:
        yield Claims(client, stage)


def received(stage: Stage, asset: str = "ETH", address: str = "") -> list[str]:
    return [format(amount.normalize(), "f") for amount in stage.networks[asset].received(address or ADDRESSES[asset]).values()]


def fund(stage: Stage, amount: str, asset: str = "ETH") -> None:
    stage.networks[asset].funds = Decimal(amount)


async def send(stage: Stage, asset: str = "ETH", passes: int = 2, **networks: ChainAdapter) -> None:
    async with stage.copy(**networks) as copy:
        for _ in range(passes):
            await copy.pay_out(asset)
            stage.networks[asset].mine(6)


async def maximum(claims: Claims) -> Decimal:
    claims.stage.clock.advance(60)
    params = {"deposit_asset": "SOL", "payout_asset": "ETH", "rate_type": "floating"}

    return Decimal((await claims.client.get("/quote", params=params)).json()["maximum"])


@pytest.mark.both_modes
@pytest.mark.parametrize("asset", ["ETH", "SOL", "BTC"])
async def test_a_claim_sends_coins_worth_10_usd(stage: Stage, asset: str) -> None:
    async with faucet(stage, WITH_BTC) as claims:
        assert await claims.told(asset) == (201, {"asset": asset, "amount": AMOUNTS[asset], "tx_hash": None})
        await send(stage, asset)

        assert received(stage, asset) == [AMOUNTS[asset]]
        assert await stage.column(STATUSES) == ["confirmed"]


async def test_the_page_is_told_how_much_each_coin_gives_without_a_request_to_a_network(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage, replace(SERVER, offer=WITHOUT_BITCOIN), ETH=eth) as claims:
        assert told(await claims.client.get("/faucet")) == (200, {"amounts": {asset: AMOUNTS[asset] for asset in ("ETH", "SOL")}})

    async with faucet(stage, WITH_BTC, ETH=eth) as claims:
        assert told(await claims.client.get("/faucet")) == (200, {"amounts": AMOUNTS})

    assert "balance" not in eth.calls


@pytest.mark.both_modes
async def test_the_answer_carries_the_transaction_as_soon_as_it_is_signed(stage: Stage) -> None:
    async with faucet(stage, WAITING) as claims, stage.copy() as copy, asyncio.timeout(WAITING.faucet.answer_wait_seconds / 3):
        claiming = asyncio.create_task(claims.claim())

        while not claiming.done():
            await copy.pay_out("ETH")
            await asyncio.sleep(0.05)

        assert [(await claiming).json()["tx_hash"]] == await stage.tx_hashes()


@pytest.mark.both_modes
async def test_a_delayed_transaction_leaves_the_answer_without_it_and_is_sent_later(stage: Stage) -> None:
    async with faucet(stage, replace(SERVER, faucet=replace(FAUCET_LIMITS, answer_wait_seconds=0.05, check_seconds=0.01))) as claims:
        assert (await claims.claim()).json()["tx_hash"] is None

        await send(stage)

    assert received(stage) == [AMOUNTS["ETH"]]


async def test_the_wait_for_the_transaction_counts_from_the_start_of_the_claim(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async def slow_balance() -> None:
        await asyncio.sleep(2.5)

    eth.before["balance"] = slow_balance
    config = replace(SERVER, faucet=replace(FAUCET_LIMITS, answer_wait_seconds=3, check_seconds=0.01))

    async with faucet(stage, config, ETH=eth) as claims, asyncio.timeout(4.5):
        assert (await claims.claim()).json()["tx_hash"] is None


async def test_a_claim_is_answered_and_health_told_when_its_transaction_cannot_be_looked_up(stage: Stage) -> None:
    async with faucet(stage) as claims:
        async with session(stage.database_url) as owner:
            await owner.execute("ALTER TABLE payment_txs RENAME COLUMN tx_hash TO renamed")

        assert await claims.told() == (201, {"asset": "ETH", "amount": AMOUNTS["ETH"], "tx_hash": None})
        assert await health(claims.client) == (200, "DEGRADED: UNHANDLED_ERROR")

    assert await stage.column(STATUSES) == ["queued"]


def test_the_amount_is_rounded_down() -> None:
    assert faucet_amount(Decimal(10), Decimal(1500), digits=4, decimals=18) == Decimal("0.006666")


@pytest.mark.parametrize(
    ("asset", "address", "ip"),
    [
        ("ETH", THIRD_ETH, IP),
        ("SOL", "", IP),
        ("ETH", OTHER_ETH, OTHER_IP),
        ("ETH", OTHER_ETH.lower(), OTHER_IP),
        ("ETH", "0x" + OTHER_ETH[2:].upper(), OTHER_IP),
    ],
    ids=["same IP", "same IP, other coin", "same address", "address in lower case", "address in upper case"],
)
async def test_coins_are_given_once_a_day_for_an_ip_address_and_for_a_wallet_address(stage: Stage, asset: str, address: str, ip: str) -> None:
    async with faucet(stage) as claims:
        assert await claims.status_of() == 201
        assert await claims.told(asset, address, ip) == LIMIT

    assert len(await stage.column(STATUSES)) == 1


async def test_another_ip_address_and_another_wallet_address_get_coins_too(stage: Stage) -> None:
    async with faucet(stage) as claims:
        assert [await claims.status_of(), await claims.status_of(address=THIRD_ETH, ip=OTHER_IP)] == [201, 201]


async def test_the_day_counts_from_the_claim_and_then_nothing_is_kept_of_it(stage: Stage) -> None:
    async with faucet(stage) as claims:
        await claims.claim()
        stage.clock.advance(DAY - 1)

        assert await claims.told() == LIMIT

        stage.clock.advance(1)

        assert await claims.status_of(ip=OTHER_IP) == 201

    assert await stage.column(CLAIMS) == [OTHER_IP]


async def test_the_ip_address_is_deleted_after_a_day_also_when_nobody_claims_again(stage: Stage) -> None:
    async with faucet(stage, replace(SERVER, faucet=replace(SERVER.faucet, forget_seconds=0.01))) as claims:
        await claims.claim()
        await claims.claim(address=THIRD_ETH, ip=OTHER_IP)
        stage.clock.advance(DAY - 1)
        await asyncio.sleep(0.1)

        assert len(await stage.column(CLAIMS)) == 2

        stage.clock.advance(1)

        async def is_forgotten() -> bool:
            return await stage.column(CLAIMS) == []

        await eventually(is_forgotten)


async def test_an_ipv6_network_counts_as_one_address(stage: Stage) -> None:
    async with faucet(stage) as claims:
        assert await claims.status_of(ip="2001:db8:1:2::1") == 201
        assert await claims.told(address=THIRD_ETH, ip="2001:db8:1:2:ffff::2") == LIMIT


@pytest.mark.parametrize(
    "second",
    [("ETH", THIRD_ETH, IP), ("SOL", "", IP), ("ETH", OTHER_ETH.lower(), OTHER_IP)],
    ids=["same IP", "same IP, other coin", "same address"],
)
@pytest.mark.parametrize("copies", [1, 2])
async def test_two_claims_at_once_give_coins_once(stage: Stage, second: tuple[str, str, str], copies: int) -> None:
    networks = {asset: InterferingNetwork(stage.networks[asset]) for asset in ADDRESSES}

    networks["ETH"].after["balance"] = networks["SOL"].after["balance"] = meeting(2)

    async with faucet(stage, **networks) as first, faucet(stage, **networks) as other:
        both = [first, other if copies == 2 else first]
        answers = await asyncio.gather(both[0].told(), both[1].told(*second))

    assert sorted(status for status, _ in answers) == [201, 429]
    assert len(await stage.column(STATUSES)) == 1


async def test_a_failed_bot_check_and_a_used_up_limit_cost_no_request_to_the_network(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage, ETH=eth) as claims:
        assert await claims.told(token="bad-token") == refusal(403, "BOT_CHECK")  # noqa: S106 - a refused token
        assert "balance" not in eth.calls
        assert await stage.column(STATUSES) == []
        assert await stage.column(CLAIMS) == []

        assert await claims.status_of() == 201
        eth.calls.clear()

        assert await claims.told() == LIMIT
        assert eth.calls == []


@pytest.mark.parametrize(
    ("asset", "address", "field"),
    [
        ("ETH", PAYOUT_SOL, "address"),
        ("SOL", OTHER_ETH, "address"),
        ("ETH", "0x123", "address"),
        ("BTC", OTHER_ETH, "address"),
        ("DOGE", OTHER_ETH, "asset"),
    ],
)
async def test_a_wrong_address_or_coin_is_named(stage: Stage, asset: str, address: str, field: str) -> None:
    async with faucet(stage) as claims:
        assert await claims.told(asset, address) == refusal(422, "VALIDATION", field)

    assert await stage.column(CLAIMS) == []


async def test_money_reserved_for_a_swap_is_not_given_out_and_the_refusal_uses_up_nothing(stage: Stage) -> None:
    fund(stage, "0.012")

    async with faucet(stage) as claims:
        await create(claims.client, **SOL_TO_ETH)

        assert await claims.told() == EMPTY
        assert (await stage.column(CLAIMS), await stage.column(STATUSES)) == ([], [])

        fund(stage, "0.02")

        assert await claims.status_of() == 201


@pytest.mark.parametrize("asset", ["ETH", "SOL", "BTC"])
async def test_the_faucet_leaves_a_tenth_of_the_wallet_alone(stage: Stage, asset: str) -> None:
    almost_enough = {"ETH": "0.00694", "SOL": "0.1388", "BTC": "0.000222"}[asset]
    fund(stage, almost_enough, asset)

    async with faucet(stage, WITH_BTC) as claims:
        assert await claims.told(asset) == EMPTY

        fund(stage, {"ETH": "0.00695", "SOL": "0.139", "BTC": "0.000223"}[asset], asset)

        assert await claims.status_of(asset) == 201


async def test_a_claim_stays_taken_off_the_free_funds_until_the_balance_surely_shows_it(stage: Stage) -> None:
    fund(stage, "0.02")

    async with faucet(stage) as claims:
        untouched = await maximum(claims)
        await claims.claim()
        queued = await maximum(claims)

        await send(stage, passes=1)
        in_block = await maximum(claims)
        await send(stage, passes=1)
        confirmed = await maximum(claims)

        assert await stage.column(STATUSES) == ["confirmed"]
        stage.clock.advance(MARGIN_SECONDS)
        settled = await maximum(claims)

    assert queued < untouched
    assert confirmed == in_block < queued
    assert in_block < settled < untouched


async def test_a_claim_of_one_coin_takes_nothing_off_the_other(stage: Stage) -> None:
    fund(stage, "0.012")

    async with faucet(stage) as claims:
        await claims.claim("SOL")

        response = await create(claims.client, **SOL_TO_ETH)

    assert response.status_code == 201


async def test_an_open_claim_is_not_promised_to_a_swap(stage: Stage) -> None:
    fund(stage, "0.012")

    async with faucet(stage) as claims:
        await claims.claim()

        response = await create(claims.client, **SOL_TO_ETH)

    assert (response.status_code, response.json()["code"]) == (503, "NO_LIQUIDITY")


async def test_a_claim_that_waits_for_a_retry_stays_taken_off(stage: Stage) -> None:
    fund(stage, "0.012")
    stage.networks["ETH"].refused_addresses.add(OTHER_ETH)

    async with faucet(stage) as claims:
        await claims.claim()
        await send(stage, passes=1)

        assert await stage.column(STATUSES) == ["retry_wait"]

        response = await create(claims.client, **SOL_TO_ETH)

    assert (response.status_code, response.json()["code"]) == (503, "NO_LIQUIDITY")


@pytest.mark.parametrize("state", [TxKind.UNKNOWN, TxKind.PENDING])
async def test_a_failed_claim_whose_transaction_may_still_go_through_stays_taken_off(stage: Stage, state: TxKind) -> None:
    fund(stage, "0.02")

    async with faucet(stage) as claims:
        await claims.claim()

        async with stage.copy() as copy:
            await copy.pay_out("ETH")
            tx_hash = str((await stage.tx_hashes())[0])
            open_one = await maximum(claims)

            for _ in range(HOUR // MINUTE + 2):
                stage.networks["ETH"].forced_states[tx_hash] = TxState(state)
                await copy.pay_out("ETH")
                stage.clock.advance(MINUTE)

        assert await stage.column(STATUSES) == ["failed"]
        assert await maximum(claims) == open_one
        assert await health(claims.client) == (200, "LOW: ETH; DEGRADED: QUEUE_STUCK ETH")


@pytest.mark.parametrize("state", [TxKind.REVERTED, TxKind.DEAD])
async def test_a_claim_that_failed_for_good_frees_its_money_and_still_counts_for_the_day(stage: Stage, state: TxKind) -> None:
    fund(stage, "0.02")

    async with faucet(stage) as claims:
        untouched = await maximum(claims)
        await claims.claim()

        async with stage.copy() as copy:
            await copy.pay_out("ETH")
            stage.networks["ETH"].forced_states[str((await stage.tx_hashes())[0])] = TxState(state)
            await copy.pay_out("ETH")

        assert await stage.column(STATUSES) == ["failed"]
        assert await maximum(claims) == untouched
        assert await claims.told() == LIMIT


async def test_the_faucet_does_not_count_towards_the_daily_payout_limit(stage: Stage) -> None:
    config = replace(SERVER, offer=replace(OFFER, daily_payout_usd=Decimal(12)))

    async with faucet(stage, config) as claims:
        before = await maximum(claims)
        await claims.claim()

        assert await maximum(claims) == before
        await send(stage)

        assert await maximum(claims) == before


def one_claim_left_for_two(stage: Stage) -> InterferingNetwork:
    fund(stage, "0.012")
    eth = InterferingNetwork(stage.networks["ETH"])
    eth.after["balance"] = meeting(2)

    return eth


@pytest.mark.parametrize("copies", [1, 2])
async def test_two_claims_at_once_for_the_last_coins_give_them_once(stage: Stage, copies: int) -> None:
    eth = one_claim_left_for_two(stage)

    async with faucet(stage, ETH=eth) as first, faucet(stage, ETH=eth) as other:
        both = [first, other if copies == 2 else first]
        answers = await asyncio.gather(both[0].told(), both[1].told(address=THIRD_ETH, ip=OTHER_IP))

    assert sorted(status for status, _ in answers) == [201, 503]
    assert len(await stage.column(STATUSES)) == 1


async def claim_in_turn(claims: Claims, count: int) -> list[int]:
    return [await claims.status_of(address=f"0x{number:040x}", ip=f"198.51.100.{number}") for number in range(1, count + 1)]


async def test_all_claims_together_get_100_usd_of_a_coin_a_day(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage, ETH=eth) as claims:
        assert [await claims.status_of("SOL", PAYOUT_SOL, THIRD_IP), *await claim_in_turn(claims, 10)] == [201] * 11

        async with session(stage.database_url) as owner:
            await owner.execute("UPDATE payments SET status = 'failed' WHERE kind = 'faucet'")

        eth.calls.clear()

        assert await claims.told() == EMPTY
        assert eth.calls == []
        assert await claims.status_of("SOL") == 201

    assert len(await stage.column(CLAIMS)) == 12


async def test_a_claim_refused_for_the_daily_total_may_be_made_a_day_after_the_first_ones(stage: Stage) -> None:
    async with faucet(stage) as claims:
        await claim_in_turn(claims, 10)
        stage.clock.advance(DAY - 1)

        assert await claims.told() == EMPTY

        stage.clock.advance(1)

        assert await claims.status_of() == 201


async def test_all_claims_together_get_100_usd_of_bitcoin_a_day(stage: Stage) -> None:
    keys = BitcoinKeys("DEPOSIT_SEED", DEPOSIT_SEED, "signet")

    async with faucet(stage, WITH_BTC) as claims:
        answers = [await claims.status_of("BTC", keys.address(number), f"198.51.100.{number}") for number in range(1, 11)]

        assert answers == [201] * 10
        assert await claims.told("BTC", keys.address(11)) == EMPTY
        assert await claims.status_of("ETH", ip="198.51.100.1") == 429


@pytest.mark.parametrize("spelling", [BECH32.upper(), BECH32], ids=["in upper case", "as before"])
async def test_a_bitcoin_address_written_in_capitals_is_the_same_address(stage: Stage, spelling: str) -> None:
    async with faucet(stage, WITH_BTC) as claims:
        assert await claims.status_of("BTC", BECH32) == 201
        assert await claims.told("BTC", spelling, OTHER_IP) == LIMIT


async def test_two_old_bitcoin_addresses_that_differ_only_in_case_are_two_addresses(stage: Stage) -> None:
    async with faucet(stage, WITH_BTC) as claims:
        assert await claims.status_of("BTC", SOME_BTC) == 201

    assert await stage.column("SELECT address FROM faucet_claims") == [SOME_BTC]


@pytest.mark.both_modes
async def test_a_bitcoin_claim_on_its_way_holds_the_next_payout_back_for_one_block(stage: Stage) -> None:
    async with faucet(stage, WITH_BTC) as claims, stage.copy() as copy:
        assert await claims.status_of("BTC") == 201
        await copy.pay_out("BTC")
        swap = await stage.queue_payout(copy, **ETH_TO_BTC)
        await copy.pay_out("BTC")

        assert (await stage.status(swap), len(await stage.tx_hashes())) == ("paying_out", 1)

        stage.networks["BTC"].mine()
        await copy.pay_out("BTC")

        assert len(await stage.tx_hashes()) == 2

        stage.networks["BTC"].mine()
        await copy.pay_out("BTC")

        assert await stage.status(swap) == "completed"

    assert received(stage, "BTC") != []
    assert stage.paid_out(swap) != []


@pytest.mark.both_modes
async def test_a_waiting_bitcoin_payout_is_signed_before_a_claim_made_earlier(stage: Stage) -> None:
    async with faucet(stage, WITH_BTC) as claims, stage.copy() as copy:
        assert await claims.status_of("BTC") == 201
        await stage.queue_payout(copy, **ETH_TO_BTC)
        await copy.pay_out("BTC")

        assert await stage.column("SELECT kind FROM payments JOIN payment_txs ON payment_id = payments.id") == ["payout"]


@pytest.mark.parametrize("copies", [1, 2])
async def test_two_claims_at_once_for_the_last_place_of_the_day_give_coins_once(stage: Stage, copies: int) -> None:
    async with faucet(stage) as first, faucet(stage) as other, session(stage.database_url) as owner:
        await claim_in_turn(first, 9)
        await hold_inserts(owner, "faucet_claims")
        held = asyncio.create_task(first.claim())
        await until_waiting_in_the_database(owner, 1, held)
        late = asyncio.create_task((other if copies == 2 else first).claim(address=THIRD_ETH, ip=OTHER_IP))
        await until_waiting_in_the_database(owner, 2, late)
        await release_inserts(owner)

        assert [answer.status_code for answer in await asyncio.gather(held, late)] == [201, 503]

    assert (len(await stage.column(CLAIMS)), len(await stage.column(STATUSES))) == (10, 10)


async def until_waiting_in_the_database(owner: asyncpg.Connection, sessions: int, task: asyncio.Task[Response]) -> None:
    query = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"

    async with asyncio.timeout(10):
        while not task.done() and await owner.fetchval(query) < sessions:
            pass


async def hold_inserts(owner: asyncpg.Connection, table: str) -> None:
    await owner.execute("CREATE FUNCTION held() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN PERFORM pg_advisory_xact_lock(1); RETURN NEW; END'")
    await owner.execute(f"CREATE TRIGGER held BEFORE INSERT ON {table} EXECUTE FUNCTION held()")
    await owner.execute("SELECT pg_advisory_lock(1)")


async def release_inserts(owner: asyncpg.Connection) -> None:
    await owner.execute("SELECT pg_advisory_unlock(1)")


@pytest.mark.parametrize("first", ["faucet_claims", "swaps"], ids=["the claim saves first", "the swap saves first"])
async def test_a_claim_and_a_swap_at_once_never_get_the_same_coins(stage: Stage, first: str) -> None:
    fund(stage, "0.012")

    async with faucet(stage) as claims, session(stage.database_url) as owner:
        await hold_inserts(owner, first)
        requests = {"faucet_claims": claims.claim, "swaps": partial(create, claims.client, **SOL_TO_ETH)}
        held = asyncio.create_task(requests.pop(first)())
        await until_waiting_in_the_database(owner, 1, held)
        [other] = [asyncio.create_task(request()) for request in requests.values()]
        await until_waiting_in_the_database(owner, 2, other)
        await release_inserts(owner)
        answers = await asyncio.gather(held, other)

    assert [answer.status_code for answer in answers] == [201, 503]


@pytest.mark.both_modes
async def test_an_address_that_takes_no_transfers_is_refused_and_holds_no_payout_back(stage: Stage) -> None:
    refusing = THIRD_ETH
    stage.networks["ETH"].refused_addresses.add(refusing)

    async with faucet(stage) as claims:
        assert await claims.status_of(address=refusing) == 201

        async with stage.copy() as copy:
            swap = await stage.queue_payout(copy, **SOL_TO_ETH)
            await copy.pay_out("ETH")

            assert await stage.column(STATUSES) == ["queued"]

            stage.networks["ETH"].mine(6)
            await copy.pay_out("ETH")
            stage.networks["ETH"].mine(6)
            await copy.pay_out("ETH")

            assert await stage.status(swap) == "completed"

            for wait in PAYMENT_LIMITS.retry_waits_seconds:
                assert await stage.column(STATUSES) == ["retry_wait"]
                stage.clock.advance(wait)
                await copy.pay_out("ETH")

        assert await stage.column(STATUSES) == ["failed"]
        assert await claims.told(address=refusing, ip=OTHER_IP) == LIMIT

    assert received(stage, address=refusing) == []
    assert len(await stage.tx_hashes()) == 1


async def test_one_pass_tries_one_claim_so_a_payout_never_waits_for_many_refusing_ones(stage: Stage) -> None:
    refusing = [f"0x{number:040x}" for number in range(1, 4)]
    stage.networks["ETH"].refused_addresses.update(refusing)
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage) as claims:
        for number, address in enumerate([*refusing, THIRD_ETH]):
            await claims.claim(address=address, ip=f"203.0.113.{number}")

        async with stage.copy(ETH=eth) as copy:
            await copy.pay_out("ETH")

            assert eth.receivers == refusing[:1]

            for _ in refusing:
                await copy.pay_out("ETH")

    assert eth.receivers == [*refusing, THIRD_ETH]
    assert await stage.column(STATUSES) == ["retry_wait", "retry_wait", "retry_wait", "sent"]


async def test_a_claim_whose_signing_gets_no_answer_lets_the_next_one_have_its_turn(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage) as claims:
        await claims.claim()
        await claims.claim(address=THIRD_ETH, ip=OTHER_IP)

        async with stage.copy(ETH=eth) as copy:
            eth.before["sign"] = provider_down
            await copy.pay_out("ETH")
            del eth.before["sign"]
            await copy.pay_out("ETH")

    assert eth.receivers == [OTHER_ETH, THIRD_ETH]
    assert await stage.column(STATUSES) == ["retry_wait", "sent"]


async def test_payouts_of_users_go_before_the_faucet(stage: Stage) -> None:
    async with faucet(stage) as claims:
        await claims.claim()

        async with stage.copy() as copy:
            swap = await stage.queue_payout(copy, **SOL_TO_ETH)
            await copy.pay_out("ETH")

            assert await stage.status(swap) == "paying_out"
            assert await stage.column("SELECT kind FROM payments JOIN payment_txs ON payment_id = payments.id") == ["payout"]


async def test_a_network_that_is_down_refuses_claims_and_signs_nothing(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage, ETH=eth) as claims:
        await claims.claim()

        async with session(stage.database_url) as owner:
            await owner.execute("UPDATE chain_state SET silent_since = now(), down_since = now() WHERE asset = 'ETH'")

        eth.calls.clear()
        down = refusal(503, "PROVIDER_DOWN", asset="ETH")

        assert await claims.told(address=THIRD_ETH, ip=OTHER_IP, token="bad-token") == down  # noqa: S106 - a refused token
        assert eth.calls == []
        await send(stage, ETH=eth)

        assert "sign" not in eth.calls
        assert await stage.column(STATUSES) == ["queued"]


async def test_a_balance_that_cannot_be_read_refuses_the_claim_and_uses_up_nothing(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with faucet(stage, ETH=eth) as claims:
        eth.before["balance"] = provider_down

        assert await claims.told() == refusal(503, "PROVIDER_DOWN", asset="ETH")
        assert await stage.column(CLAIMS) == []


async def test_a_crash_while_saving_a_claim_leaves_no_payment_behind(stage: Stage) -> None:
    async with faucet(stage) as claims:
        async with stage.crash_on_writing("faucet_claims"):
            with pytest.raises(asyncpg.RaiseError):
                await claims.claim()

        assert (await stage.column(CLAIMS), await stage.column(STATUSES)) == ([], [])
        assert await claims.status_of() == 201


@pytest.mark.both_modes
@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("call", ["sign", "broadcast", "tx_state"])
async def test_a_crash_at_any_step_of_sending_pays_a_claim_once(stage: Stage, moment: str, call: str) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])
    getattr(eth, moment)[call] = crash

    async with faucet(stage) as claims:
        await claims.claim()

        async with stage.copy(ETH=eth) as crashing:

            async def pay_until_it_crashes() -> None:
                for _ in range(3):
                    await crashing.pay_out("ETH")
                    stage.networks["ETH"].mine(6)

            with pytest.raises(Crash):
                await pay_until_it_crashes()

        await send(stage, passes=4)

    assert received(stage) == [AMOUNTS["ETH"]]
    assert len(await stage.tx_hashes()) == 1


@pytest.mark.both_modes
async def test_two_copies_that_sign_a_claim_at_once_send_it_once(stage: Stage) -> None:
    networks = signing_together(stage.networks["ETH"])

    async with faucet(stage) as claims:
        await claims.claim()

        async with stage.copy(ETH=networks[0]) as old, stage.copy(ETH=networks[1]) as new:
            await asyncio.gather(old.pay_out("ETH"), new.pay_out("ETH"))

        await send(stage)

    assert received(stage) == [AMOUNTS["ETH"]]
    assert len(await stage.tx_hashes()) == 1


async def test_a_claim_sends_no_event_to_any_swap(stage: Stage) -> None:
    async with faucet(stage) as claims:
        await claims.claim()
        await send(stage)

    assert await stage.column("SELECT type FROM events") == []
