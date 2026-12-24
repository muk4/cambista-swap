from dataclasses import replace

import httpx
import pytest
from bot_check_switch import switch_bot_check
from failing_payments import OTHER_ETH, THIRD_ETH
from serving import outside_world, serving_from_environment
from swapping import ETH_TO_SOL, refusal, swapping, told

from cambista import main
from cambista.config import FAUCET_LIMITS, OFFER, Config

pytestmark = pytest.mark.anyio

WITHOUT_TOKEN = {name: value for name, value in ETH_TO_SOL.items() if name != "turnstile_token"}
CLAIM = {"asset": "ETH", "address": OTHER_ETH}
CLOUDFLARE = "challenges.cloudflare.com"


@pytest.fixture
def asked_outside(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    hosts: list[str] = []

    async def refuse(_transport: object, request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)

        return httpx.Response(200, json={"success": False})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)

    return hosts


def set_the_environment(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("MEMORY_NETWORKS", "true")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "made-up-secret")


def warnings_about_the_check(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.levelname for record in caplog.records if "bot check is off" in record.getMessage()]


async def test_with_the_check_off_no_token_is_needed_and_cloudflare_is_not_asked(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    asked_outside: list[str],
) -> None:
    switch_bot_check(monkeypatch, is_on=False)

    set_the_environment(database_url, monkeypatch)

    async with serving_from_environment(monkeypatch) as client:
        swap = await client.post("/swaps", json=WITHOUT_TOKEN)
        claim = await client.post("/faucet", json=CLAIM)

    assert (swap.status_code, claim.status_code) == (201, 201)
    assert asked_outside == []
    assert warnings_about_the_check(caplog) == ["WARNING"]


async def test_with_the_check_on_cloudflare_is_asked_about_every_token(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    asked_outside: list[str],
) -> None:
    set_the_environment(database_url, monkeypatch)

    async with serving_from_environment(monkeypatch) as client:
        swap = await client.post("/swaps", json=ETH_TO_SOL)
        claim = await client.post("/faucet", json={**CLAIM, "turnstile_token": "any-token"})

    assert told(swap) == told(claim) == refusal(403, "BOT_CHECK")
    assert asked_outside == [CLOUDFLARE, CLOUDFLARE]
    assert warnings_about_the_check(caplog) == []


@pytest.mark.parametrize(
    ("is_on", "status", "hosts", "warnings"),
    [(False, 201, [], ["WARNING"]), (True, 403, [CLOUDFLARE], [])],
    ids=["off", "on"],
)
async def test_an_example_obeys_the_same_switch(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    asked_outside: list[str],
    *,
    is_on: bool,
    status: int,
    hosts: list[str],
    warnings: list[str],
) -> None:
    switch_bot_check(monkeypatch, is_on=is_on)
    set_the_environment(database_url, monkeypatch)
    token = {"turnstile_token": "any-token"} if is_on else {}

    async with serving_from_environment(monkeypatch) as client:
        example = await client.post("/swaps/example", json={"rate_type": "floating", **token})

    assert example.status_code == status, example.text
    assert asked_outside == hosts
    assert warnings_about_the_check(caplog) == warnings


async def test_with_the_check_off_validation_and_the_limits_still_refuse(database_url: str) -> None:
    config = Config(
        database_url="",
        offer=replace(OFFER, active_swaps=1),
        faucet=replace(FAUCET_LIMITS, answer_wait_seconds=0),
        request_limit=100,
    )
    bot_check = main.outside_bot_check(Config(database_url="", is_bot_check_on=False))

    async with swapping(database_url, outside=replace(outside_world(), bot_check=bot_check), config=config) as client:
        wrong_address = await client.post("/swaps", json={**WITHOUT_TOKEN, "payout_address": "nowhere"})
        swaps = [await client.post("/swaps", json=WITHOUT_TOKEN) for _ in range(2)]
        claims = [await client.post("/faucet", json={**CLAIM, "address": address}) for address in (OTHER_ETH, THIRD_ETH)]
        flood = [await client.post("/swaps", json={}) for _ in range(100)]

    assert told(wrong_address) == refusal(422, "VALIDATION", "payout_address")
    assert [answer.status_code for answer in swaps] == [201, 503]
    assert swaps[1].json()["code"] == "SWAP_LIMIT"
    assert [answer.status_code for answer in claims] == [201, 429]
    assert claims[1].json()["code"] == "FAUCET_LIMIT"
    assert told(flood[-1]) == refusal(429, "RATE_LIMITED")
