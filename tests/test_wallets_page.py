import asyncio
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from alerting import Watched, degraded, watched
from swapping import create, refusal, told

if TYPE_CHECKING:
    from httpx import Response

pytestmark = pytest.mark.anyio


def wallet(asset: str, **fields: object) -> dict[str, object]:
    return {"asset": asset, "is_test": False, "is_low": False, **fields}


async def wallets(service: Watched) -> Response:
    return await service.client.get("/wallets")


def balance_reads(service: Watched) -> dict[str, int]:
    return {asset: line.calls.count("balance") for asset, line in service.lines.items()}


async def test_every_payout_wallet_and_the_eth_test_wallet_are_shown(database_url: str) -> None:
    async with watched(database_url) as service:
        service.networks["ETH"].funds = Decimal("0.25")
        service.networks["SOL"].funds = Decimal("1.2")
        service.networks["BTC"].funds = Decimal("0.004")
        service.networks["ETH"].test_funds = Decimal("0.075")
        service.clock.advance(60)
        answer = await wallets(service)

    assert answer.status_code == 200
    assert answer.json() == [
        wallet("ETH", address="memory-eth-payouts", balance="0.25", value_usd="400", free="0.225"),
        wallet("SOL", address="memory-sol-payouts", balance="1.2", value_usd="96", free="1.08", is_low=True),
        wallet("BTC", address="memory-btc-payouts", balance="0.004", value_usd="200", free="0.0036"),
        wallet("ETH", is_test=True, address="memory-eth-0", balance="0.075", value_usd="120", free=None),
    ]


async def test_free_funds_leave_out_what_swaps_have_reserved(database_url: str) -> None:
    async with watched(database_url) as service:
        swap = (await create(service.client)).json()
        answer = await wallets(service)

    assert answer.json()[1]["free"] == format((Decimal(90) - Decimal(swap["payout_amount"])).normalize(), "f")


async def test_balances_are_read_at_most_once_a_minute_however_many_visitors_there_are(database_url: str) -> None:
    async with watched(database_url) as service:
        service.clock.advance(3600)
        before = balance_reads(service)
        await asyncio.gather(*(wallets(service) for _ in range(20)))
        service.clock.advance(59)
        await wallets(service)
        within_a_minute = balance_reads(service)
        service.clock.advance(1)
        await wallets(service)

    assert within_a_minute == {"ETH": before["ETH"] + 2, "SOL": before["SOL"] + 1, "BTC": before["BTC"] + 1}
    assert balance_reads(service) == {"ETH": before["ETH"] + 4, "SOL": before["SOL"] + 2, "BTC": before["BTC"] + 2}


async def test_without_any_balance_the_answer_names_the_network_and_health_tells_it(database_url: str) -> None:
    async with watched(database_url, silent=("SOL",)) as service:
        answer = await wallets(service)

        assert told(answer) == refusal(503, "PROVIDER_DOWN", asset="SOL")
        assert await service.health() == degraded("PROVIDER_DOWN SOL")
