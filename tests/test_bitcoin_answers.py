import asyncio
import json
import tracemalloc
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from aiohttp import web
from bitcoin_switch import WITH_BITCOIN
from paid_from import unpaid
from serving import health, outside_world, serving
from test_bitcoin_watching import AMOUNT, PASS_SECONDS, SENT, SOMEBODY, TIP, pays, watching

from cambista.chains.base import Deposit, ProviderUnavailableError, RejectedError, Transfer, WrongNetworkError
from cambista.config import BITCOIN, Config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from test_bitcoin_watching import Watch

pytestmark = pytest.mark.anyio

MEGABYTE = 1_000_000
PAGE = "<html><title>Just a moment...</title>Transaction not found, wrong version</html>"
FUNDING = "d" * 64
NOTHING_SPENT = {"funded_txo_sum": 0, "spent_txo_sum": 0}
ASKS: dict[str, Callable[[Watch], Awaitable[object]]] = {
    "check": lambda watch: watch.network.check_testnet(),
    "balance": lambda watch: watch.network.balance(SOMEBODY),
    "state": lambda watch: watch.network.tx_state(SENT),
    "send": lambda watch: watch.network.broadcast(SENT),
    "deposit": lambda watch: watch.network.deposit_state(Deposit(SOMEBODY, SENT.tx_hash, AMOUNT)),
    "payout": lambda watch: watch.network.sign(Transfer(None, SOMEBODY, AMOUNT)),
    "refund": lambda watch: watch.network.sign(Transfer(1, SOMEBODY, AMOUNT, deposit=FUNDING)),
    "fee": lambda watch: watch.network.transfer_fee(Transfer(None, SOMEBODY, AMOUNT)),
}


def answering(watch: Watch, part: str, text: str, status: int = 200) -> None:
    watch.provider.failure = lambda path: web.Response(status=status, text=text) if part in path else None


def long_list(address: str, size: int, kept: int = 50) -> str:
    padding = [{"scriptpubkey": "6a", "scriptpubkey_type": "op_return", "value": 0}] * (size // kept // 70)
    paid = {"scriptpubkey_address": address, "value": 1000}
    transactions = [
        {"txid": f"{number:064x}", "vin": [{"txid": FUNDING, "vout": 0}], "vout": [paid, *padding], "status": {"confirmed": False}}
        for number in range(kept)
    ]

    return json.dumps(transactions)


@pytest.mark.parametrize("said", [PAGE, "", "null", "0" * 63, "0" * 65, "not found", '{"error": 1}'])
async def test_only_another_hash_is_a_wrong_network(said: str) -> None:
    async with watching() as watch:
        answering(watch, "block-height", said)

        with pytest.raises(ProviderUnavailableError, match="something else than a hash"):
            await watch.network.check_testnet()

        answering(watch, "block-height", "1" * 64)

        with pytest.raises(WrongNetworkError):
            await watch.network.check_testnet()


async def test_a_page_instead_of_the_first_block_lets_the_other_networks_start(database_url: str) -> None:
    async with watching() as watch:
        watch.provider.failure = lambda _path: web.Response(text=PAGE)
        world = outside_world()
        outside = replace(world, networks={**world.networks, "BTC": watch.network})

        async with serving(Config(database_url=database_url, offer=WITH_BITCOIN), outside=outside) as client:
            assert (await health(client))[0] == 200


@pytest.mark.parametrize(
    ("part", "said"),
    [
        ("blocks/tip/hash", PAGE),
        ("block/", PAGE),
        ("block/", json.dumps({"id": "b" * 64, "height": 500, "timestamp": 0})),
        ("block/", json.dumps({"id": TIP[1], "height": -1, "timestamp": 0})),
        ("block/", json.dumps({"id": TIP[1], "height": "500", "timestamp": 0})),
        ("block/", json.dumps({"height": 500, "timestamp": 0})),
    ],
)
async def test_an_unclear_newest_block_is_no_answer(part: str, said: str) -> None:
    async with watching() as watch:
        answering(watch, part, said)

        with pytest.raises(ProviderUnavailableError):
            await watch.network.find_deposits(unpaid(), None)


@pytest.mark.parametrize(
    "said",
    [
        PAGE,
        '{"spent": true}',
        json.dumps({"spent": True, "txid": "e" * 64}),
        json.dumps({"spent": False, "txid": "e" * 64, "status": {"confirmed": True}}),
        json.dumps({"spent": True, "txid": "e" * 64, "status": {"confirmed": "yes"}}),
    ],
)
async def test_an_unclear_spending_never_makes_a_payment_dead(said: str) -> None:
    async with watching() as watch:
        answering(watch, "outspend", said)

        with pytest.raises(ProviderUnavailableError):
            await watch.network.tx_state(SENT)


async def test_a_page_with_the_words_of_an_answer_decides_nothing() -> None:
    async with watching() as watch:
        answering(watch, "tx/", PAGE, status=404)

        with pytest.raises(ProviderUnavailableError):
            await watch.network.tx_state(SENT)

    async with watching() as watch:
        answering(watch, "tx", PAGE, status=400)

        with pytest.raises(ProviderUnavailableError):
            await watch.network.broadcast(SENT)


@pytest.mark.parametrize("said", [PAGE, "", "ok"])
async def test_a_payment_is_sent_only_when_the_answer_is_its_hash(said: str) -> None:
    async with watching() as watch:
        answering(watch, "tx", said)

        with pytest.raises(ProviderUnavailableError):
            await watch.network.broadcast(SENT)


@pytest.mark.parametrize("totals", [{"funded_txo_sum": 1, "spent_txo_sum": 2}, {"funded_txo_sum": -1, "spent_txo_sum": -1}, {}])
async def test_an_impossible_balance_is_no_answer(totals: dict[str, int]) -> None:
    async with watching() as watch:
        answering(watch, "address", json.dumps({"chain_stats": NOTHING_SPENT}))
        assert await watch.network.balance(SOMEBODY) == 0
        answering(watch, "address", json.dumps({"chain_stats": totals}))

        with pytest.raises(ProviderUnavailableError):
            await watch.network.balance(SOMEBODY)


@pytest.mark.parametrize("asked", ASKS)
async def test_no_answer_is_read_past_the_limit(asked: str) -> None:
    async with watching() as watch:
        is_over = asyncio.Event()

        async def answer_that_stops_over_the_limit() -> AsyncGenerator[bytes]:
            yield b" " * (BITCOIN.most_answer_bytes + 1)
            await is_over.wait()

        watch.provider.failure = lambda _path: web.Response(body=answer_that_stops_over_the_limit())

        try:
            with pytest.raises(ProviderUnavailableError, match=f"more than {BITCOIN.most_answer_bytes} bytes"):
                await ASKS[asked](watch)
        finally:
            is_over.set()


async def test_long_answers_below_the_limit_are_not_kept() -> None:
    async with watching() as watch:
        addresses = watch.addresses(20)
        lists = {address: long_list(address, int(0.6 * BITCOIN.most_answer_bytes)) for address in addresses}
        watch.provider.failure = lambda path: web.Response(text=lists[path.split("/")[1]]) if path.startswith("address") else None
        assert all(MEGABYTE < len(said) < BITCOIN.most_answer_bytes for said in lists.values())
        tracemalloc.start()

        try:
            before = tracemalloc.get_traced_memory()[0]

            readings = [await watch.look(addresses) for _ in range(10)]
            kept = tracemalloc.get_traced_memory()[0] - before
        finally:
            tracemalloc.stop()

        assert readings[-1].is_complete
        assert kept < 5 * MEGABYTE


async def test_a_lost_connection_stops_every_request_for_a_while() -> None:
    async with watching() as watch:
        await watch.look([])
        await watch.provider.stop()

        with pytest.raises(ProviderUnavailableError, match="lost its connection"):
            await watch.network.balance(SOMEBODY)

        with pytest.raises(ProviderUnavailableError, match="was not asked"):
            await watch.network.balance(SOMEBODY)

        watch.ticks.now += BITCOIN.first_pause_seconds

        with pytest.raises(ProviderUnavailableError, match="lost its connection"):
            await watch.network.balance(SOMEBODY)

        watch.ticks.now += 2 * BITCOIN.first_pause_seconds - 1

        with pytest.raises(ProviderUnavailableError, match="was not asked"):
            await watch.network.balance(SOMEBODY)


async def test_a_payment_that_conflicts_with_a_waiting_one_is_refused() -> None:
    async with watching() as watch:
        said = 'sendrawtransaction RPC error: {"code":-26,"message":"txn-mempool-conflict"}'
        answering(watch, "tx", said, status=400)

        with pytest.raises(RejectedError):
            await watch.network.broadcast(SENT)


async def test_a_payment_is_asked_about_right_after_it_was_sent() -> None:
    async with watching() as watch:
        assert (await watch.network.tx_state(SENT)).kind == "unknown"
        watch.provider.failure = lambda path: web.Response(text=SENT.tx_hash) if path == "tx" else None
        await watch.network.broadcast(SENT)
        watch.show(pays(SOMEBODY, SENT.tx_hash))

        assert (await watch.network.tx_state(SENT)).kind == "pending"


async def test_an_absurd_height_or_time_does_not_stop_the_network_until_a_restart() -> None:
    async with watching() as watch:
        assert (await watch.look([])).is_current
        absurd = json.dumps({"id": "b" * 64, "height": 9_999_999, "timestamp": 0})
        watch.provider.failure = lambda path: (
            web.Response(text="b" * 64) if "tip" in path else web.Response(text=absurd) if path.startswith("block/") else None
        )
        watch.ticks.now += BITCOIN.tip_seconds
        assert not (await watch.look([])).is_current
        watch.provider.failure = None
        started_at = watch.ticks.now

        while (await watch.look([])).is_current is False:
            assert watch.ticks.now - started_at <= BITCOIN.newest_block_seconds + PASS_SECONDS
            await asyncio.sleep(0)

        assert watch.ticks.now - started_at > BITCOIN.newest_block_seconds - BITCOIN.tip_seconds
