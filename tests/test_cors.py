import json
from typing import TYPE_CHECKING

import pytest
from database_session import first_column
from swapping import ETH_TO_SOL, refusal, swapping, told

if TYPE_CHECKING:
    from httpx import Response

pytestmark = pytest.mark.anyio

FRONTEND = "http://localhost:4200"
OTHER_ORIGINS = [
    "https://evil.example",
    "http://localhost:4201",
    "https://localhost:4200",
    "http://localhost:4200.evil.example",
    "http://evil.localhost:4200",
    "null",
]
QUOTE = {"deposit_asset": "ETH", "payout_asset": "SOL", "rate_type": "floating"}


def grant(response: Response) -> str | None:
    return response.headers.get("access-control-allow-origin")


async def test_the_frontend_may_read_answers_and_send_json(database_url: str) -> None:
    preflight = {"Origin": FRONTEND, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}

    async with swapping(database_url) as client:
        answered = await client.get("/quote", params=QUOTE, headers={"Origin": FRONTEND})
        allowed = await client.options("/swaps", headers=preflight)

    assert (grant(answered), allowed.status_code, grant(allowed)) == (FRONTEND, 200, FRONTEND)


@pytest.mark.parametrize("origin", OTHER_ORIGINS)
async def test_another_origin_may_neither_read_an_answer_nor_send_json(database_url: str, origin: str) -> None:
    preflight = {"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}

    async with swapping(database_url) as client:
        answers = [
            await client.get("/quote", params=QUOTE, headers={"Origin": origin}),
            await client.get("/health", headers={"Origin": origin}),
            await client.get("/swaps/unknown", headers={"Origin": origin}),
        ]
        refused = await client.options("/swaps", headers=preflight)

    assert [grant(answer) for answer in answers] == [None] * 3
    assert (refused.status_code, grant(refused)) == (400, None)


@pytest.mark.parametrize(
    "content_type",
    ["text/plain", "text/plain;charset=UTF-8", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", None],
)
async def test_another_origin_cannot_create_a_swap_without_a_preflight(database_url: str, content_type: str | None) -> None:
    headers = {"Origin": "https://evil.example"}

    if content_type:
        headers["Content-Type"] = content_type

    async with swapping(database_url) as client:
        answer = await client.post("/swaps", content=json.dumps(ETH_TO_SOL), headers=headers)

    assert told(answer) == refusal(422, "VALIDATION", "body")
    assert grant(answer) is None
    assert await first_column(database_url, "SELECT count(*) FROM swaps") == [0]
