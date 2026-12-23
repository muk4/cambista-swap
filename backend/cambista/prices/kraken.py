from decimal import Decimal
from typing import TYPE_CHECKING, Annotated

import httpx
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from collections.abc import Mapping

PAIRS = {"BTC": ("XBTUSD", "XXBTZUSD"), "ETH": ("ETHUSD", "XETHZUSD"), "SOL": ("SOLUSD", "SOLUSD")}

Price = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]


class _Ticker(BaseModel):
    c: tuple[Price, str]


class _Answer(BaseModel):
    error: list[str]
    result: dict[str, _Ticker] = {}


class KrakenRefusedError(Exception):
    pass


class KrakenPrices:
    def __init__(self, url: str, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._url = url
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    async def usd_prices(self) -> Mapping[str, Decimal]:
        async with httpx.AsyncClient(base_url=self._url, timeout=self._timeout_seconds, transport=self._transport) as client:
            response = await client.get("/0/public/Ticker", params={"pair": ",".join(pair for pair, _ in PAIRS.values())})

        response.raise_for_status()
        answer = _Answer.model_validate_json(response.content)

        if answer.error:
            raise KrakenRefusedError(answer.error)

        return {coin: answer.result[name].c[0] for coin, (_, name) in PAIRS.items()}
