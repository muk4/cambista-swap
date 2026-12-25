from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from alerting import OK, SERVER, degraded, low, watched
from bitcoin_switch import WITH_BITCOIN, WITHOUT_BITCOIN
from swapping import BTC_TO_ETH, ETH_TO_BTC, ETH_TO_SOL, SOME_BTC, create, refusal, told

from cambista.config import IS_BITCOIN_ON, OFFER, Config
from cambista.main import memory_networks, outside_networks

if TYPE_CHECKING:
    from stage import Stage

    from cambista.domain.offer import Offer

pytestmark = pytest.mark.anyio

MAINNET = "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq"
WALLETS = [("ETH", False), ("SOL", False), ("ETH", True)]
SERVER_WITHOUT_BITCOIN = replace(SERVER, offer=WITHOUT_BITCOIN)


def test_bitcoin_is_on() -> None:
    assert IS_BITCOIN_ON
    assert OFFER == WITH_BITCOIN


@pytest.mark.parametrize(("offer", "codes"), [(WITH_BITCOIN, ["ETH", "SOL", "BTC"]), (WITHOUT_BITCOIN, ["ETH", "SOL"])])
def test_only_the_networks_of_the_offered_coins_run(offer: Offer, codes: list[str]) -> None:
    config = Config(database_url="", memory_networks=True, offer=offer)

    assert [asset.code for asset in offer.offered] == codes
    assert (offer.find("BTC") is not None) == ("BTC" in codes)
    assert [*memory_networks(offer)] == [*outside_networks(config)] == codes


@pytest.mark.parametrize(("form", "field"), [(BTC_TO_ETH, "deposit_asset"), (ETH_TO_BTC, "payout_asset")])
async def test_while_it_is_off_nothing_is_quoted_or_swapped_for_bitcoin(database_url: str, form: dict[str, str], field: str) -> None:
    async with watched(database_url, SERVER_WITHOUT_BITCOIN) as service:
        asked = {name: value for name, value in {**ETH_TO_SOL, **form}.items() if name in {"deposit_asset", "payout_asset", "rate_type"}}
        assert told(await service.client.get("/quote", params=asked)) == refusal(422, "VALIDATION", field)
        assert told(await create(service.client, **form)) == refusal(422, "VALIDATION", field)
        schema = (await service.client.get("/openapi.json")).text

    assert "BTC" not in schema


async def test_while_it_is_off_health_and_the_wallets_say_nothing_about_bitcoin(database_url: str) -> None:
    async with watched(database_url, SERVER_WITHOUT_BITCOIN) as service:
        await service.execute("UPDATE chain_state SET silent_since = now(), down_since = now() WHERE asset = 'BTC'")
        await service.execute("UPDATE prices SET updated_at = now() - interval '2 hours' WHERE asset = 'BTC'")
        await service.execute(
            """
            WITH stuck AS (
                INSERT INTO payments (kind, asset, to_address, amount, status) VALUES ('faucet', 'BTC', $1, 1, 'failed') RETURNING id
            )
            INSERT INTO payment_txs (payment_id, tx_hash, raw_tx, chain_data, amount, state, confirmations)
            SELECT id, 'stuck', '', '{}', 1, 'pending', 0 FROM stuck
            """,
            SOME_BTC,
        )
        await service.execute("INSERT INTO health_events (code, detail, last_seen) VALUES ('PROVIDER_DOWN', 'BTC', $1)", service.clock())

        assert await service.health() == OK
        assert [(wallet["asset"], wallet["is_test"]) for wallet in (await service.client.get("/wallets")).json()] == WALLETS


async def test_once_it_is_on_health_tells_about_bitcoin(database_url: str) -> None:
    async with watched(database_url, replace(SERVER, offer=WITH_BITCOIN)) as service:
        await service.execute("UPDATE chain_state SET silent_since = now(), down_since = now() WHERE asset = 'BTC'")

        assert await service.health() == degraded("PROVIDER_DOWN BTC")


@pytest.mark.parametrize(("form", "field"), [(BTC_TO_ETH, "refund_address"), (ETH_TO_BTC, "payout_address")])
async def test_a_mainnet_address_is_refused_with_its_field(stage: Stage, form: dict[str, str], field: str) -> None:
    assert told(await create(stage.client, **{**form, field: MAINNET})) == refusal(422, "VALIDATION", field)
    assert await stage.column("SELECT id FROM swaps") == []
    assert (await create(stage.client, **form)).status_code == 201


async def test_while_it_is_off_the_faucet_gives_no_bitcoin(database_url: str) -> None:
    claim = {"asset": "BTC", "address": SOME_BTC, "turnstile_token": "good-token"}

    async with watched(database_url, SERVER_WITHOUT_BITCOIN) as service:
        assert told(await service.client.post("/faucet", json=claim)) == refusal(422, "VALIDATION", "asset")
        assert [*(await service.client.get("/faucet")).json()["amounts"]] == ["ETH", "SOL"]


async def test_once_it_is_on_a_low_bitcoin_wallet_is_told_and_shown(database_url: str) -> None:
    async with watched(database_url, replace(SERVER, offer=WITH_BITCOIN)) as service:
        service.networks["BTC"].funds = Decimal("0.0008")
        service.clock.advance(60)

        assert await service.health() == low("BTC")

        shown = (await service.client.get("/wallets")).json()

    assert [(wallet["asset"], wallet["is_test"], wallet["is_low"]) for wallet in shown] == [
        ("ETH", False, False),
        ("SOL", False, False),
        ("BTC", False, True),
        ("ETH", True, False),
    ]
    assert (shown[2]["balance"], shown[2]["value_usd"], shown[2]["free"]) == ("0.0008", "40", "0.00072")


async def test_a_copy_without_bitcoin_still_serves_the_other_side_of_an_open_swap(stage: Stage) -> None:
    swap = await stage.create(**ETH_TO_BTC)
    stage.deposit(swap)
    stage.networks["ETH"].mine(6)
    only_old = {asset: network for asset, network in stage.networks.items() if asset != "BTC"}
    older = replace(stage, networks=only_old, config=Config(database_url=""))

    async with older.copy() as copy:
        assert [name for name in copy.loops if "BTC" in name] == []
        await copy.work()
        assert await stage.status(swap) == "paying_out"

    async with stage.copy() as copy:
        await stage.finish(copy)

    assert await stage.status(swap) == "completed"
