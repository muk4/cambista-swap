from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from serving import PRICES, eventually, outside_world, serving

from cambista.config import Config
from cambista.prices.memory import MemoryPrices

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from httpx import AsyncClient, Response

    from cambista.main import Outside

GOOD_TOKEN = "good-token"  # noqa: S105 - the only token the test check lets through
PAYOUT_SOL = "So11111111111111111111111111111111111111112"
REFUND_ETH = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"
ETH_TO_SOL = {
    "deposit_asset": "ETH",
    "payout_asset": "SOL",
    "rate_type": "floating",
    "amount": "0.01",
    "payout_address": PAYOUT_SOL,
    "refund_address": REFUND_ETH,
    "turnstile_token": GOOD_TOKEN,
}
SOL_TO_ETH = {"deposit_asset": "SOL", "payout_asset": "ETH", "amount": "0.1", "payout_address": REFUND_ETH, "refund_address": PAYOUT_SOL}
SOME_BTC = "mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn"
ETH_TO_BTC = {"payout_asset": "BTC", "payout_address": SOME_BTC}
BTC_TO_ETH = {"deposit_asset": "BTC", "payout_asset": "ETH", "amount": "0.0003", "payout_address": REFUND_ETH, "refund_address": SOME_BTC}
DOUBLE_ETH = {**PRICES, "ETH": Decimal(3200)}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 23, 12, 4, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@asynccontextmanager
async def swapping(database_url: str, outside: Outside | None = None, config: Config | None = None) -> AsyncGenerator[AsyncClient]:
    settings = config or Config(database_url=database_url)

    async with serving(replace(settings, database_url=database_url), outside=outside or outside_world()) as client:
        await price_of_eth(client, "20")

        yield client


async def price_of_eth(client: AsyncClient, rate: str) -> None:
    async def refreshed() -> bool:
        response = await client.get("/quote", params={"deposit_asset": "ETH", "payout_asset": "SOL", "rate_type": "floating"})

        return response.status_code == 200 and response.json()["rate"] == rate

    await eventually(refreshed)


def moving_prices() -> MemoryPrices:
    return MemoryPrices(PRICES)


def told(response: Response) -> tuple[int, object]:
    return response.status_code, response.json()


def refusal(status: int, code: str, *fields: str, **params: str) -> tuple[int, object]:
    return status, {"code": code, "fields": list(fields), "params": params}


async def create(client: AsyncClient, **changes: str) -> Response:
    return await client.post("/swaps", json={**ETH_TO_SOL, **changes})
