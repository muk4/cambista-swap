from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient
from serving import eventually, health, outside_world
from swapping import ETH_TO_SOL, Clock, refusal, told

from cambista.config import Config
from cambista.main import Outside, create_app

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from fastapi import FastAPI
    from httpx import Response

pytestmark = pytest.mark.anyio

PROXY_HEADER = "CF-Connecting-IP"
PROXY = "10.0.0.7"
VISITOR = "203.0.113.5"
NEIGHBOUR = "198.51.100.9"
FRONTEND = "http://localhost:4200"
QUOTE = {"deposit_asset": "ETH", "payout_asset": "SOL", "rate_type": "floating"}
RATE_LIMITED = refusal(429, "RATE_LIMITED")


@asynccontextmanager
async def limited(database_url: str, header: str = PROXY_HEADER, limit: int = 120) -> AsyncGenerator[tuple[FastAPI, Clock]]:
    config = Config(database_url=database_url, client_address_header=header, request_limit=limit)
    world = outside_world()
    clock = Clock()
    app = create_app(config, Outside(world.prices, world.bot_check, world.networks, clock))

    async with app.router.lifespan_context(app):
        async with caller(app, VISITOR) as client:

            async def healthy() -> bool:
                clock.advance(config.request_window_seconds)

                return await health(client) == (200, "OK")

            await eventually(healthy)

        clock.advance(config.request_window_seconds)

        yield app, clock


@asynccontextmanager
async def caller(app: FastAPI, address: str, peer: str = PROXY) -> AsyncGenerator[AsyncClient]:
    headers = {PROXY_HEADER: address} if address else {}

    async with AsyncClient(transport=ASGITransport(app=app, client=(peer, 50000)), base_url="http://test", headers=headers) as client:
        yield client


async def ask(client: AsyncClient, times: int, headers: dict[str, str] | None = None) -> list[int]:
    return [(await client.get("/quote", params=QUOTE, headers=headers)).status_code for _ in range(times)]


async def quote(app: FastAPI, address: str, peer: str = PROXY, headers: dict[str, str] | None = None) -> Response:
    async with caller(app, address, peer) as client:
        return await client.get("/quote", params=QUOTE, headers=headers)


async def use_up(app: FastAPI, address: str, peer: str = PROXY) -> None:
    async with caller(app, address, peer) as client:
        assert await ask(client, 120) == [200] * 120


async def test_the_121st_request_within_a_minute_is_refused(database_url: str) -> None:
    async with limited(database_url) as (app, _):
        await use_up(app, VISITOR)

        assert told(await quote(app, VISITOR)) == RATE_LIMITED


async def test_the_minute_slides_with_each_request_instead_of_starting_over(database_url: str) -> None:
    async with limited(database_url) as (app, clock), caller(app, VISITOR) as client:
        assert await ask(client, 1) == [200]
        clock.advance(30)
        assert await ask(client, 119) == [200] * 119
        clock.advance(29.9)
        assert await ask(client, 1) == [429]
        clock.advance(0.2)
        assert await ask(client, 2) == [200, 429]
        clock.advance(30)
        assert await ask(client, 120) == [200] * 119 + [429]


async def test_refused_requests_do_not_put_off_the_next_allowed_one(database_url: str) -> None:
    async with limited(database_url) as (app, clock), caller(app, VISITOR) as client:
        assert await ask(client, 120) == [200] * 120

        for _ in range(5):
            clock.advance(10)
            assert await ask(client, 50) == [429] * 50

        clock.advance(10.1)
        assert await ask(client, 120) == [200] * 120


async def test_one_visitor_at_the_limit_does_not_block_another(database_url: str) -> None:
    async with limited(database_url) as (app, _):
        await use_up(app, VISITOR)

        assert (await quote(app, NEIGHBOUR)).status_code == 200


async def test_requests_of_every_kind_count_together(database_url: str) -> None:
    async with limited(database_url, limit=6) as (app, _), caller(app, VISITOR) as client:
        counted = [
            await client.get("/quote", params=QUOTE),
            await client.get("/health"),
            await client.post("/swaps", json=ETH_TO_SOL),
            await client.get("/swaps/unknown"),
            await client.get("/swaps/unknown/events"),
            await client.get("/no-such-page"),
        ]
        refused = [
            await client.get("/quote", params=QUOTE),
            await client.get("/health"),
            await client.post("/swaps", json=ETH_TO_SOL),
            await client.get("/swaps/unknown"),
            await client.get("/swaps/unknown/events"),
            await client.get("/no-such-page"),
        ]

    assert 429 not in [response.status_code for response in counted]
    assert [told(response) for response in refused] == [RATE_LIMITED] * 6


async def test_the_page_can_read_the_refusal(database_url: str) -> None:
    async with limited(database_url, limit=1) as (app, _):
        await quote(app, VISITOR)
        refused = await quote(app, VISITOR, headers={"Origin": FRONTEND})

    assert told(refused) == RATE_LIMITED
    assert refused.headers["access-control-allow-origin"] == FRONTEND


async def test_the_preflight_is_neither_counted_nor_refused(database_url: str) -> None:
    preflight = {"Origin": FRONTEND, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}

    async with limited(database_url, limit=1) as (app, _), caller(app, VISITOR) as client:
        before = [(await client.options("/swaps", headers=preflight)).status_code for _ in range(3)]
        first = await client.get("/quote", params=QUOTE)
        after = (await client.options("/swaps", headers=preflight)).status_code

    assert (before, first.status_code, after) == ([200, 200, 200], 200, 200)


@pytest.mark.parametrize("name", ["X-Forwarded-For", "X-Real-IP", "True-Client-IP", "Forwarded", "CF-Connecting-IPv6"])
async def test_a_header_the_client_writes_does_not_escape_the_limit(database_url: str, name: str) -> None:
    async with limited(database_url) as (app, _):
        await use_up(app, VISITOR)

        assert told(await quote(app, VISITOR, headers={name: NEIGHBOUR})) == RATE_LIMITED


@pytest.mark.parametrize("name", ["X-Forwarded-For", "X-Real-IP", "True-Client-IP", "Forwarded", "CF-Connecting-IPv6"])
async def test_a_header_the_client_writes_does_not_use_up_another_persons_limit(database_url: str, name: str) -> None:
    async with limited(database_url) as (app, _):
        async with caller(app, VISITOR) as client:
            assert await ask(client, 130, {name: NEIGHBOUR}) == [200] * 120 + [429] * 10

        await use_up(app, NEIGHBOUR)


async def test_only_the_address_the_proxy_wrote_last_is_believed(database_url: str) -> None:
    async with limited(database_url) as (app, _):
        await use_up(app, VISITOR)

        async with caller(app, "") as client:
            twice = [(PROXY_HEADER, NEIGHBOUR), (PROXY_HEADER, VISITOR)]
            refused = await client.get("/quote", params=QUOTE, headers=twice)

    assert told(refused) == RATE_LIMITED


@pytest.mark.parametrize("written", ["not-an-address", f"{NEIGHBOUR}, {VISITOR}", ""])
async def test_a_value_that_is_not_one_address_counts_for_whoever_sent_the_request(database_url: str, written: str) -> None:
    async with limited(database_url) as (app, _):
        await use_up(app, "", peer=VISITOR)

        assert told(await quote(app, "", peer=VISITOR, headers={PROXY_HEADER: written})) == RATE_LIMITED


async def test_without_a_proxy_the_header_is_not_believed(database_url: str) -> None:
    async with limited(database_url, header="") as (app, _):
        await use_up(app, NEIGHBOUR, peer=VISITOR)

        assert told(await quote(app, "192.0.2.1", peer=VISITOR)) == RATE_LIMITED
        assert (await quote(app, "192.0.2.1", peer=NEIGHBOUR)).status_code == 200


@pytest.mark.parametrize(
    ("first", "second", "shared"),
    [
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff:ffff:ffff:ffff", True),
        ("2001:db8:1:2::1", "2001:0DB8:0001:0002:0000:0000:0000:0001", True),
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
        ("::ffff:203.0.113.5", "203.0.113.5", True),
        ("::ffff:203.0.113.5", "::ffff:203.0.113.6", False),
        ("203.0.113.5", "203.0.113.6", False),
    ],
)
async def test_an_ipv6_network_of_64_bits_counts_as_one_visitor(database_url: str, first: str, second: str, shared: bool) -> None:  # noqa: FBT001 - a test case value
    async with limited(database_url) as (app, _):
        await use_up(app, first)

        assert (await quote(app, second)).status_code == (429 if shared else 200)
