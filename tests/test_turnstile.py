import asyncio
import time
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

import httpx
import pytest

from cambista.bot_check.turnstile import TurnstileCheck

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.anyio

URL = "https://challenges.example/turnstile/v0/siteverify"
SECRET = "made-up-secret"  # noqa: S105 - made up for this test, opens nothing


def check(handler: Callable[[httpx.Request], httpx.Response], secret: str = SECRET) -> TurnstileCheck:
    return TurnstileCheck(URL, secret, 0.2, httpx.MockTransport(handler))


def passing(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "error-codes": [], "hostname": "example.com"})


async def test_the_token_and_the_secret_are_posted_to_cloudflare_and_a_success_passes() -> None:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)

        return passing(request)

    assert await check(answer).passes("token-from-the-page")
    assert [(request.method, str(request.url)) for request in asked] == [("POST", URL)]
    assert parse_qs(asked[0].content.decode()) == {"secret": [SECRET], "response": ["token-from-the-page"]}


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={"success": False, "error-codes": ["invalid-input-response"]}),
        httpx.Response(200, json={"error-codes": []}),
        httpx.Response(200, json={"success": "maybe"}),
        httpx.Response(200, json={"success": "true"}),
        httpx.Response(200, json={"success": 1}),
        httpx.Response(200, text="<html>"),
        httpx.Response(500, json={"success": True}),
        httpx.Response(302, json={"success": True}, headers={"location": "https://elsewhere.example"}),
    ],
)
async def test_anything_but_a_clear_success_is_refused(answer: httpx.Response) -> None:
    assert not await check(lambda _request: answer).passes("token")


async def test_it_is_refused_when_cloudflare_cannot_be_reached() -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        message = "no route"
        raise httpx.ConnectError(message, request=request)

    assert not await check(unreachable).passes("token")


async def test_a_silent_cloudflare_is_given_up_on() -> None:
    async def silent(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)

        return httpx.Response(200, json={"success": True})

    started_at = time.monotonic()

    assert not await TurnstileCheck(URL, SECRET, 0.2, httpx.MockTransport(silent)).passes("token")
    assert time.monotonic() - started_at < 2


@pytest.mark.parametrize(("secret", "token"), [("", "token"), (SECRET, ""), (SECRET, "t" * 2049), (SECRET, "tok\u00e9n"), (SECRET, "\ud800")])
async def test_cloudflare_is_not_asked_without_a_secret_or_a_usable_token(secret: str, token: str) -> None:
    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("Cloudflare was asked")

    assert not await check(unexpected, secret).passes(token)


async def test_the_secret_does_not_reach_the_log(caplog: pytest.LogCaptureFixture) -> None:
    assert not await check(lambda _request: httpx.Response(500)).passes("token")
    assert caplog.messages != []
    assert SECRET not in caplog.text
