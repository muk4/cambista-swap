from decimal import Decimal
from typing import TYPE_CHECKING

import httpx
import pytest
from pydantic import ValidationError

from cambista.prices.kraken import KrakenPrices, KrakenRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.anyio


def ticker(last: str) -> dict[str, object]:
    return {"a": ["0", "1", "1.000"], "c": [last, "0.1"]}


RESULT = {"XXBTZUSD": ticker("46987.60000"), "XETHZUSD": ticker("1515.34000"), "SOLUSD": ticker("59.58000")}
ANSWER: dict[str, object] = {"error": list[str](), "result": RESULT}


def kraken(respond: Callable[[httpx.Request], httpx.Response]) -> KrakenPrices:
    return KrakenPrices("https://kraken.example", timeout_seconds=1, transport=httpx.MockTransport(respond))


async def test_all_three_coins_come_from_one_request_without_a_key() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)

        return httpx.Response(200, json=ANSWER)

    prices = await kraken(respond).usd_prices()

    assert prices == {"BTC": Decimal("46987.6"), "ETH": Decimal("1515.34"), "SOL": Decimal("59.58")}
    assert [str(request.url) for request in requests] == ["https://kraken.example/0/public/Ticker?pair=XBTUSD%2CETHUSD%2CSOLUSD"]
    assert "authorization" not in requests[0].headers
    assert "api-key" not in requests[0].headers


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500, json=ANSWER),
        httpx.Response(200, text="<html>maintenance</html>"),
        httpx.Response(200, json={"error": ["EService:Unavailable"], "result": {}}),
        httpx.Response(200, json={"error": ["EQuery:Unknown asset pair"], "result": RESULT}),
        httpx.Response(200, json={"error": [], "result": {"XETHZUSD": ticker("1515.34")}}),
        httpx.Response(200, json={"error": [], "result": {**RESULT, "SOLUSD": ticker("0.00000")}}),
        httpx.Response(200, json={"error": [], "result": {**RESULT, "SOLUSD": ticker("-1")}}),
        httpx.Response(200, json={"error": [], "result": {**RESULT, "SOLUSD": ticker("NaN")}}),
        httpx.Response(200, json={"error": [], "result": {**RESULT, "SOLUSD": ticker("Infinity")}}),
    ],
)
async def test_an_answer_that_cannot_be_trusted_gives_no_prices(answer: httpx.Response) -> None:
    with pytest.raises((httpx.HTTPStatusError, ValidationError, KrakenRefusedError, KeyError)):
        await kraken(lambda _request: answer).usd_prices()
