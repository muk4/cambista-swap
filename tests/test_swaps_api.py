import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import asyncpg
import httpx
import pytest
from database_session import first_column, session
from httpx import ASGITransport, AsyncClient
from serving import outside_world, serving, wait_until_healthy
from swapping import (
    DOUBLE_ETH,
    ETH_TO_SOL,
    GOOD_TOKEN,
    PAYOUT_SOL,
    REFUND_ETH,
    Clock,
    create,
    moving_prices,
    price_of_eth,
    refusal,
    swapping,
    told,
)

from cambista import main
from cambista.bot_check.memory import MemoryBotCheck
from cambista.bot_check.turnstile import TurnstileCheck
from cambista.config import Config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator

    from cambista.prices.memory import MemoryPrices

pytestmark = pytest.mark.anyio


def offline_prices(_url: str, _timeout_seconds: float) -> MemoryPrices:
    return moving_prices()


async def swaps_and_events(database_url: str) -> list[object]:
    return await first_column(database_url, "SELECT count(*) FROM swaps UNION ALL SELECT count(*) FROM events")


async def test_a_new_swap_waits_for_a_deposit_to_its_own_address(database_url: str) -> None:
    async with swapping(database_url) as client:
        response = await create(client)
        body = response.json()
        read = await client.get(f"/swaps/{body['id']}")

    assert response.status_code == 201
    assert uuid.UUID(body["id"]).version == 4
    assert body == {
        "id": body["id"],
        "status": "waiting_deposit",
        "reason": None,
        "deposit_asset": "ETH",
        "payout_asset": "SOL",
        "rate_type": "floating",
        "deposit_amount": "0.01",
        "payout_amount": "0.194",
        "received_amount": None,
        "deposit_address": "memory-eth-1",
        "payout_address": PAYOUT_SOL,
        "seconds_left": body["seconds_left"],
        "refund_until": None,
        "refund": None,
        "confirmations": None,
        "leaves_further_deposits": False,
        "contact_email": None,
        "payment_tx_hash": None,
        "is_example": False,
    }
    assert 7190 <= body["seconds_left"] <= 7200
    assert read.status_code == 200
    assert read.json() == {**body, "seconds_left": read.json()["seconds_left"]}
    assert await first_column(database_url, "SELECT payout_address || ' ' || refund_address FROM swaps") == [f"{PAYOUT_SOL} {REFUND_ETH}"]


def clocked(clock: Clock) -> main.Outside:
    world = outside_world()

    return main.Outside(world.prices, world.bot_check, world.networks, clock)


@asynccontextmanager
async def timed_swap(database_url: str) -> AsyncGenerator[tuple[AsyncClient, Clock, dict[str, object]]]:
    clock = Clock()

    async with swapping(database_url, outside=clocked(clock)) as client:
        yield client, clock, (await create(client)).json()


async def test_the_console_starts_with_the_swap_being_created_and_waiting(database_url: str) -> None:
    async with timed_swap(database_url) as (client, _clock, swap):
        events = (await client.get(f"/swaps/{swap['id']}/events")).json()
        newer = (await client.get(f"/swaps/{swap['id']}/events", params={"after": events[0]["id"]})).json()
        none = (await client.get(f"/swaps/{swap['id']}/events", params={"after": events[-1]["id"]})).json()

    assert [(event["type"], event["data"], event["created_at"]) for event in events] == [
        ("swap_created", {}, "2026-12-23T12:04:00Z"),
        ("waiting_for_deposit", {"asset": "ETH"}, "2026-12-23T12:04:00Z"),
    ]
    assert events[0]["id"] < events[1]["id"]
    assert newer == events[1:]
    assert none == []


async def test_the_time_left_is_counted_by_the_server_clock_and_never_goes_below_zero(database_url: str) -> None:
    async with timed_swap(database_url) as (client, clock, swap):
        clock.advance(100.5)
        later = (await client.get(f"/swaps/{swap['id']}")).json()
        clock.advance(7200)
        over = (await client.get(f"/swaps/{swap['id']}")).json()

    assert (swap["seconds_left"], later["seconds_left"], over["seconds_left"]) == (7200, 7099, 0)
    assert over["status"] == "waiting_deposit"


async def test_the_time_to_deposit_comes_from_the_configuration(database_url: str) -> None:
    clock = Clock()

    async with swapping(database_url, outside=clocked(clock), config=Config(database_url="", deposit_window_seconds=60)) as client:
        swap = (await create(client)).json()

    assert swap["seconds_left"] == 60


async def test_a_fixed_rate_is_set_at_the_click_and_a_floating_one_stays_open(database_url: str) -> None:
    source = moving_prices()
    config = Config(database_url="", price_refresh_seconds=0.05)

    async with swapping(database_url, outside=outside_world(source), config=config) as client:
        fixed = (await create(client, rate_type="fixed")).json()
        floating = (await create(client)).json()
        source.prices = DOUBLE_ETH
        await price_of_eth(client, "40")
        fixed_later = (await client.get(f"/swaps/{fixed['id']}")).json()
        floating_later = (await client.get(f"/swaps/{floating['id']}")).json()

    assert (fixed["payout_amount"], fixed_later["payout_amount"]) == ("0.192", "0.192")
    assert (floating["payout_amount"], floating_later["payout_amount"]) == ("0.194", "0.388")
    assert await first_column(database_url, "SELECT rate::text FROM swaps ORDER BY deposit_index") == ["20", None]
    assert await first_column(database_url, "SELECT fee::text FROM swaps ORDER BY deposit_index") == ["0.04", "0.03"]
    assert await first_column(database_url, "SELECT payout_amount::text FROM swaps ORDER BY deposit_index") == ["0.192000000", None]


async def test_the_payout_and_the_rate_sent_by_the_browser_are_ignored(database_url: str) -> None:
    async with swapping(database_url) as client:
        response = await create(client, rate_type="fixed", payout_amount="1000", rate="100000", status="completed")

    assert (response.json()["payout_amount"], response.json()["status"]) == ("0.192", "waiting_deposit")


async def test_the_amount_is_rounded_down_to_what_the_asset_can_hold(database_url: str) -> None:
    async with swapping(database_url) as client:
        response = await create(
            client, deposit_asset="SOL", payout_asset="ETH", amount="0.1000000009", payout_address=REFUND_ETH, refund_address=PAYOUT_SOL
        )

    assert response.json()["deposit_amount"] == "0.1"


ETH_LIMITS = {"minimum": "0.00125", "maximum": "0.03125", "minimum_usd": "2", "maximum_usd": "50"}


@pytest.mark.parametrize(
    ("changes", "fields", "params"),
    [
        ({"payout_address": "So1111"}, ["payout_address"], {}),
        ({"payout_address": REFUND_ETH}, ["payout_address"], {}),
        ({"refund_address": "0x5AAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"}, ["refund_address"], {}),
        ({"refund_address": PAYOUT_SOL}, ["refund_address"], {}),
        ({"payout_address": "", "refund_address": "memory-eth-1"}, ["payout_address", "refund_address"], {}),
        ({"amount": "0.001"}, ["amount"], ETH_LIMITS),
        ({"amount": "0.04"}, ["amount"], ETH_LIMITS),
        ({"amount": "1e-2"}, ["amount"], {}),
        ({"rate_type": "guessed"}, ["rate_type"], {}),
        ({"deposit_asset": "BTC"}, ["deposit_asset"], {}),
        ({"payout_asset": "ETH"}, ["payout_asset"], {}),
    ],
)
async def test_a_rejected_input_is_named_with_its_field_and_nothing_is_created(
    database_url: str,
    changes: dict[str, str],
    fields: list[str],
    params: dict[str, str],
) -> None:
    async with swapping(database_url) as client:
        response = await create(client, **changes)

    assert told(response) == refusal(422, "VALIDATION", *fields, **params)
    assert await swaps_and_events(database_url) == [0, 0]


@pytest.mark.parametrize(
    ("content", "fields"),
    [
        (b"{", ["body"]),
        (b"{}", ["deposit_asset", "payout_asset", "rate_type", "amount", "payout_address", "refund_address"]),
    ],
)
async def test_an_unreadable_or_empty_body_has_the_same_error_format(database_url: str, content: bytes, fields: list[str]) -> None:
    async with swapping(database_url) as client:
        response = await client.post("/swaps", content=content, headers={"content-type": "application/json"})

    assert told(response) == refusal(422, "VALIDATION", *fields)


@pytest.mark.parametrize("token", ["", "wrong-token"])
async def test_without_a_valid_token_nothing_is_created(database_url: str, token: str) -> None:
    async with swapping(database_url) as client:
        response = await create(client, turnstile_token=token)

    assert told(response) == refusal(403, "BOT_CHECK")
    assert await swaps_and_events(database_url) == [0, 0]


async def test_a_body_without_a_token_is_refused_as_a_bot(database_url: str) -> None:
    body = {name: value for name, value in ETH_TO_SOL.items() if name != "turnstile_token"}

    async with swapping(database_url) as client:
        response = await client.post("/swaps", json=body)

    assert response.json()["code"] == "BOT_CHECK"


async def test_without_a_turnstile_secret_nothing_is_created(database_url: str) -> None:
    world = outside_world()
    unconfigured = TurnstileCheck("https://challenges.example/siteverify", "", 1)

    async with swapping(database_url, outside=main.Outside(world.prices, unconfigured, world.networks)) as client:
        response = await create(client)

    assert response.json()["code"] == "BOT_CHECK"
    assert await swaps_and_events(database_url) == [0, 0]


@pytest.mark.parametrize(("turned_on", "missing"), [((), "ETH"), (("ETH",), "SOL"), (("SOL",), "ETH")])
async def test_without_both_networks_the_provider_is_down_and_nothing_is_created(
    database_url: str,
    turned_on: tuple[str, ...],
    missing: str,
) -> None:
    world = outside_world()
    bot_check = MemoryBotCheck("good-token")
    networks = {asset: main.memory_networks()[asset] for asset in turned_on}

    async with swapping(database_url, outside=main.Outside(world.prices, bot_check, networks)) as client:
        response = await create(client)

    assert told(response) == refusal(503, "PROVIDER_DOWN", asset=missing)
    assert await swaps_and_events(database_url) == [0, 0]
    assert bot_check.asked == []


@pytest.mark.parametrize(("switch", "status"), [(None, 503), ("", 503), ("false", 503), ("true", 403)])
async def test_the_started_server_has_in_memory_networks_only_when_switched_on(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    switch: str | None,
    status: int,
) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    monkeypatch.delenv("MEMORY_NETWORKS", raising=False)

    if switch is not None:
        monkeypatch.setenv("MEMORY_NETWORKS", switch)

    monkeypatch.setattr(main, "KrakenPrices", offline_prices)
    app = main.create_app_from_environment()

    async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await wait_until_healthy(client)
        response = await create(client)

    assert response.status_code == status
    assert await swaps_and_events(database_url) == [0, 0]


async def test_every_swap_has_its_own_index_also_when_they_are_created_at_once(database_url: str) -> None:
    async with swapping(database_url) as client:
        answers = await asyncio.gather(*(create(client) for _ in range(12)))

    assert [answer.status_code for answer in answers] == [201] * 12
    assert len({answer.json()["id"] for answer in answers}) == 12
    assert sorted(answer.json()["deposit_address"] for answer in answers) == sorted(f"memory-eth-{index}" for index in range(1, 13))
    assert await first_column(database_url, "SELECT deposit_index FROM swaps ORDER BY deposit_index") == list(range(1, 13))


async def test_a_deposit_index_is_never_used_again(database_url: str) -> None:
    async with swapping(database_url) as client:
        await create(client)

        async with session(database_url) as owner:
            await owner.execute("DELETE FROM events")
            await owner.execute("DELETE FROM swaps")

        second = await create(client)

    assert second.json()["deposit_address"] == "memory-eth-2"


@pytest.mark.parametrize(
    "path",
    [
        "/swaps/8f14e45f-ceea-467a-9b36-2a1b1c9d0e11",
        "/swaps/8f14e45f-ceea-467a-9b36-2a1b1c9d0e11/events",
        "/swaps/not-a-guid",
        "/swaps/not-a-guid/events",
    ],
)
async def test_an_unknown_link_is_not_found(database_url: str, path: str) -> None:
    async with swapping(database_url) as client:
        await create(client)
        response = await client.get(path)

    assert told(response) == refusal(404, "NOT_FOUND")


@pytest.mark.parametrize("after", ["-1", "9223372036854775808", "last"])
async def test_events_are_asked_for_after_a_whole_number(database_url: str, after: str) -> None:
    async with swapping(database_url) as client:
        swap = (await create(client)).json()
        response = await client.get(f"/swaps/{swap['id']}/events", params={"after": after})

    assert told(response) == refusal(422, "VALIDATION", "after")


@pytest.mark.parametrize(("origin", "allowed"), [("http://localhost:4200", True), ("https://elsewhere.example", False)])
async def test_only_the_frontend_may_post_a_swap_from_a_browser(database_url: str, origin: str, allowed: bool) -> None:  # noqa: FBT001 - a test case value
    headers = {"origin": origin, "access-control-request-method": "POST", "access-control-request-headers": "content-type"}

    async with serving(Config(database_url=database_url)) as client:
        response = await client.options("/swaps", headers=headers)

    assert (response.headers.get("access-control-allow-origin") == origin) is allowed
    assert (response.status_code == 200) is allowed


async def test_a_swap_is_not_saved_without_its_events(database_url: str) -> None:
    async with swapping(database_url) as client:
        async with session(database_url) as owner:
            await owner.execute("ALTER TABLE events ADD CONSTRAINT refuses_the_second CHECK (type <> 'waiting_for_deposit')")

        with pytest.raises(asyncpg.CheckViolationError):
            await create(client)

    assert await swaps_and_events(database_url) == [0, 0]


async def test_a_refused_token_uses_up_no_deposit_index(database_url: str) -> None:
    async with swapping(database_url) as client:
        await create(client, turnstile_token="")
        response = await create(client)

    assert response.json()["deposit_address"] == "memory-eth-1"


class ReadingBotCheck:
    def __init__(self) -> None:
        self.client: AsyncClient | None = None
        self.statuses: list[int] = []

    async def passes(self, token: str) -> bool:
        assert token
        assert self.client is not None
        response = await self.client.get("/quote", params={"deposit_asset": "ETH", "payout_asset": "SOL", "rate_type": "floating"})
        self.statuses.append(response.status_code)

        return True


async def test_no_database_connection_is_held_while_the_bot_check_runs(database_url: str) -> None:
    world = outside_world()
    bot_check = ReadingBotCheck()
    config = Config(database_url="", database_max_connections=1)

    async with swapping(database_url, outside=main.Outside(world.prices, bot_check, world.networks), config=config) as client:
        bot_check.client = client
        response = await create(client)

    assert (bot_check.statuses, response.status_code) == ([200], 201)


def passing_turnstile() -> main.Outside:
    def passes(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True})

    world = outside_world()
    turnstile = TurnstileCheck("https://challenges.example/siteverify", "made-up-secret", 1, httpx.MockTransport(passes))

    return main.Outside(world.prices, turnstile, world.networks)


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("turnstile_token", refusal(403, "BOT_CHECK")),
        *[
            (field, refusal(422, "VALIDATION", field))
            for field in ("deposit_asset", "payout_asset", "rate_type", "amount", "payout_address", "refund_address")
        ],
    ],
)
async def test_a_lone_surrogate_is_refused_in_every_text_field(database_url: str, field: str, expected: tuple[int, object]) -> None:
    content = json.dumps({**ETH_TO_SOL, field: "\ud800"})

    async with swapping(database_url, outside=passing_turnstile()) as client:
        response = await client.post("/swaps", content=content, headers={"content-type": "application/json"})

    assert told(response) == expected
    assert await swaps_and_events(database_url) == [0, 0]


async def test_the_longest_token_cloudflare_issues_fits_in_a_body(database_url: str) -> None:
    async with swapping(database_url, outside=passing_turnstile()) as client:
        response = await create(client, turnstile_token="t" * 2048)

    assert response.status_code == 201


async def a_long_body(chunks_read: list[int]) -> AsyncIterator[bytes]:
    yield b'{"payout_address": "'

    for number in range(100):
        chunks_read.append(number)
        yield b"a" * 1024


@pytest.mark.parametrize(("declared", "chunks_read_at_most"), [({"content-length": "102420"}, 0), ({}, 4)])
async def test_a_body_over_the_limit_is_refused_without_being_read_in_full(
    database_url: str,
    declared: dict[str, str],
    chunks_read_at_most: int,
) -> None:
    chunks_read: list[int] = []
    headers = {"content-type": "application/json", "origin": "http://localhost:4200", **declared}

    async with swapping(database_url, config=Config(database_url="", max_request_body_bytes=4096)) as client:
        response = await client.post("/swaps", content=a_long_body(chunks_read), headers=headers)

    assert told(response) == refusal(422, "VALIDATION", "body")
    assert response.headers["access-control-allow-origin"] == "http://localhost:4200"
    assert len(chunks_read) <= chunks_read_at_most
    assert await swaps_and_events(database_url) == [0, 0]


async def test_the_body_limit_comes_from_the_configuration(database_url: str) -> None:
    async with swapping(database_url, config=Config(database_url="", max_request_body_bytes=64)) as client:
        response = await create(client, turnstile_token=GOOD_TOKEN)

    assert told(response) == refusal(422, "VALIDATION", "body")


@pytest.mark.parametrize(
    ("status", "is_at_the_limit", "address", "shown"),
    [
        ("failed", False, "us@demo.example", (True, "us@demo.example")),
        ("failed", False, "", (True, None)),
        ("paying_out", False, "us@demo.example", (False, None)),
        ("paying_out", True, "us@demo.example", (True, "us@demo.example")),
        ("completed", True, "", (True, None)),
    ],
)
async def test_only_a_swap_that_returns_no_further_deposits_tells_whom_to_write_to(
    database_url: str, status: str, *, is_at_the_limit: bool, address: str, shown: tuple[bool, str | None]
) -> None:
    async with swapping(database_url, config=Config(database_url="", contact_email=address)) as client:
        swap = (await create(client)).json()
        assert swap["contact_email"] is None

        async with session(database_url) as owner:
            await owner.execute("UPDATE swaps SET status = $1, is_deposit_limit_reached = $2", status, is_at_the_limit)

        body = (await client.get(f"/swaps/{swap['id']}")).json()
        assert (body["leaves_further_deposits"], body["contact_email"]) == shown
