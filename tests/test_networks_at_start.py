import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from bitcoin_switch import WITH_BITCOIN, WITHOUT_BITCOIN
from interfering_network import InterferingNetwork, never_answers, provider_down
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from mempool_stand_in import mempool_stand_in
from scripted_provider import API_KEY, scripted_provider
from serving import eventually, health, outside_world, serving
from swapping import ETH_TO_SOL, SOL_TO_ETH, create, swapping

from cambista.chains.base import WrongNetworkError
from cambista.chains.btc.keys import BitcoinKeys
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.sol.keys import SolanaKeys
from cambista.config import Config, load_config
from cambista.main import bitcoin_network, create_app, outside_networks

if TYPE_CHECKING:
    from httpx import AsyncClient
    from interfering_network import Interference

    from cambista.main import Outside

pytestmark = pytest.mark.anyio

KEYS = {"ALCHEMY_API_KEY": API_KEY, "PAYOUT_SEED": PAYOUT_SEED, "DEPOSIT_SEED": DEPOSIT_SEED}
DATABASE = {"DATABASE_URL": "postgresql://unused"}
QUICK = Config(database_url="", network_loop_seconds=0.02, network_timeout_seconds=0.3)


async def wrong_network() -> None:
    message = "chain 1"
    raise WrongNetworkError(message)


def interfering() -> tuple[InterferingNetwork, Outside]:
    world = outside_world()
    network = InterferingNetwork(world.networks["ETH"])

    return network, replace(world, networks={**world.networks, "ETH": network})


async def test_the_server_does_not_start_on_a_wrong_network(database_url: str) -> None:
    network, outside = interfering()
    network.before["check_testnet"] = wrong_network

    with pytest.raises(WrongNetworkError):
        async with serving(replace(QUICK, database_url=database_url), outside=outside):
            pass

    assert set(network.calls) == {"check_testnet"}


@pytest.mark.parametrize("outage", [provider_down, never_answers], ids=["refuses", "never answers"])
async def test_an_outage_lets_the_server_start_and_only_that_network_waits(database_url: str, outage: Interference) -> None:
    network, outside = interfering()
    other = InterferingNetwork(outside.networks["SOL"])
    network.before["check_testnet"] = outage

    async with swapping(database_url, outside=replace(outside, networks={"ETH": network, "SOL": other}), config=QUICK) as client:
        assert (await health(client))[0] == 200
        await eventually(lambda: asyncio.sleep(0, network.calls.count("check_testnet") > 2))
        await eventually(lambda: asyncio.sleep(0, "find_deposits" in other.calls))
        assert set(network.calls) == {"check_testnet"}

        network.before.clear()
        await eventually(lambda: asyncio.sleep(0, "find_deposits" in network.calls))


async def test_a_wrong_network_found_after_an_outage_stops_the_server(database_url: str) -> None:
    network, outside = interfering()
    network.before["check_testnet"] = provider_down
    stops: list[str] = []
    app = create_app(replace(QUICK, database_url=database_url), outside, stop_process=lambda: stops.append("stop"))

    async with app.router.lifespan_context(app):
        network.before["check_testnet"] = wrong_network
        await eventually(lambda: asyncio.sleep(0, bool(stops)))
        await asyncio.sleep(0.1)

    assert stops == ["stop"]
    assert set(network.calls) == {"check_testnet"}


def test_no_keys_turn_no_network_on() -> None:
    assert outside_networks(load_config(DATABASE)) == {}


def test_all_the_keys_turn_every_network_on() -> None:
    networks = outside_networks(load_config({**DATABASE, **KEYS}))

    keys = {"ETH": EthereumKeys, "SOL": SolanaKeys}

    assert list(networks) == [*keys, "BTC"]

    for asset, seed_keys in keys.items():
        network = networks[asset]
        assert network.payout_address() == seed_keys("PAYOUT_SEED", PAYOUT_SEED).address(0)
        assert network.deposit_address(1) == seed_keys("DEPOSIT_SEED", DEPOSIT_SEED).address(1)


def test_all_the_keys_do_not_turn_on_a_network_that_is_switched_off() -> None:
    config = replace(load_config({**DATABASE, **KEYS}), offer=WITHOUT_BITCOIN)

    assert list(outside_networks(config)) == ["ETH", "SOL"]


async def test_bitcoin_starts_with_the_same_keys_once_it_is_switched_on() -> None:
    config = replace(load_config({**DATABASE, **KEYS}), offer=WITH_BITCOIN)
    networks = outside_networks(config)

    assert list(networks) == ["ETH", "SOL", "BTC"]
    assert networks["BTC"].payout_address() == BitcoinKeys("PAYOUT_SEED", PAYOUT_SEED, "signet").address(0)
    assert networks["BTC"].deposit_address(1) == BitcoinKeys("DEPOSIT_SEED", DEPOSIT_SEED, "signet").address(1)


async def test_the_server_does_not_start_when_the_bitcoin_provider_is_not_on_signet(database_url: str) -> None:
    async with mempool_stand_in("0" * 64) as provider:
        config = replace(Config(database_url=database_url), offer=WITH_BITCOIN, payout_seed=PAYOUT_SEED, deposit_seed=DEPOSIT_SEED)
        network = bitcoin_network(replace(config, bitcoin=replace(config.bitcoin, provider_url=provider.url)))
        world = outside_world()

        with pytest.raises(WrongNetworkError, match="instead of 00000008819873e9"):
            async with serving(config, outside=replace(world, networks={**world.networks, "BTC": network}, close=(network.close,))):
                pass

        assert [*provider.asked] == ["block-height"]


@pytest.mark.parametrize("missing", KEYS)
def test_a_missing_key_stops_the_start_and_is_named(missing: str) -> None:
    with pytest.raises(ValueError, match=f"Without {missing} "):
        load_config({**DATABASE, **KEYS, missing: ""})


def test_one_seed_for_both_purposes_stops_the_start() -> None:
    with pytest.raises(ValueError, match="two different seeds"):
        load_config({**DATABASE, **KEYS, "DEPOSIT_SEED": f" {PAYOUT_SEED}  "})


def test_in_memory_networks_never_start_on_render() -> None:
    with pytest.raises(ValueError, match="MEMORY_NETWORKS"):
        load_config({**DATABASE, "MEMORY_NETWORKS": "true", "RENDER": "true"})


def test_in_memory_networks_take_the_place_of_the_real_one() -> None:
    networks = outside_networks(load_config({**DATABASE, **KEYS, "MEMORY_NETWORKS": "true"}))

    assert {asset: type(network).__name__ for asset, network in networks.items()} == dict.fromkeys(("ETH", "SOL", "BTC"), "MemoryNetwork")


def test_printing_the_configuration_shows_no_keys() -> None:
    shown = repr(load_config({**DATABASE, **KEYS}))

    assert [value for value in KEYS.values() if value in shown] == []


async def quote(client: AsyncClient) -> int:
    asked = {name: ETH_TO_SOL[name] for name in ("deposit_asset", "payout_asset", "rate_type")}

    return (await client.get("/quote", params=asked)).status_code


async def test_with_all_the_keys_the_form_works_and_a_swap_is_created_in_both_directions(database_url: str) -> None:
    config = load_config({**DATABASE, **KEYS})

    async with scripted_provider() as provider:
        provider.answers |= {
            "eth_blockNumber": "0x64",
            "eth_getBalance": "0xde0b6b3a7640000",
            "getBalance": {"context": {"slot": 100}, "value": 10_000_000_000},
        }
        config = replace(
            config,
            ethereum=replace(config.ethereum, provider_url=provider.url),
            solana=replace(config.solana, provider_url=provider.url),
        )
        outside = replace(outside_world(), networks=outside_networks(config))

        async with swapping(database_url, outside=outside, config=config) as client:
            assert await quote(client) == 200
            created = [await create(client), await create(client, **SOL_TO_ETH)]

    assert [response.status_code for response in created] == [201, 201]
    assert [response.json()["deposit_address"] for response in created] == [
        EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED).address(1),
        SolanaKeys("DEPOSIT_SEED", DEPOSIT_SEED).address(2),
    ]
