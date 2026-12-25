import asyncio
import contextlib
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, override

import pytest
from aiohttp import web
from bitcoin_control import Seen
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from mempool_stand_in import StandIn, View, mempool_stand_in
from paid_from import unpaid
from serving import eventually
from swapping import BTC_TO_ETH

from cambista.chains.base import (
    Deposit,
    OtherNetworkDataError,
    ProviderUnavailableError,
    Reading,
    RejectedError,
    SignedTx,
    TxKind,
    TxState,
)
from cambista.chains.btc.keys import BitcoinKeys
from cambista.chains.btc.network import BitcoinNetwork
from cambista.chains.btc.provider import BitcoinProvider
from cambista.chains.btc_address import is_btc_address
from cambista.config import BITCOIN, BitcoinConfig

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Sequence

    from stage import Stage

pytestmark = pytest.mark.anyio

PASS_SECONDS = 5
HOUR = 3600
MOST_SWAPS = 80
AMOUNT = Decimal("0.001")
TIP = (500, "a" * 64, 0)
SOMEBODY = "mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn"
SENT = SignedTx("c" * 64, b"signed", {"tx": "c" * 64, "spends": f"{'d' * 64}:0"}, AMOUNT)


class Ticks:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Watch:
    provider: StandIn
    network: BitcoinNetwork
    ticks: Ticks
    cursor: str | None = None

    def addresses(self, count: int) -> list[str]:
        return [self.network.deposit_address(index) for index in range(1, count + 1)]

    async def look(self, addresses: Sequence[str]) -> Reading:
        reading = await self.network.find_deposits(unpaid(*addresses), self.cursor)
        self.cursor = reading.cursor
        self.ticks.now += PASS_SECONDS

        return reading

    def show(self, *seen: Seen) -> None:
        self.provider.frozen = View(TIP, seen)


@asynccontextmanager
async def watching(settings: BitcoinConfig = BITCOIN, ticks: Ticks | None = None) -> AsyncGenerator[Watch]:
    ticks = ticks or Ticks()

    async with mempool_stand_in(BITCOIN.genesis_hash) as provider:
        config = replace(settings, provider_url=provider.url)
        payout_keys, deposit_keys = (BitcoinKeys("SEED", seed, config.network) for seed in (PAYOUT_SEED, DEPOSIT_SEED))
        network = BitcoinNetwork(BitcoinProvider(config, ticks), config, payout_keys, deposit_keys, is_btc_address)

        try:
            yield Watch(provider, network, ticks)
        finally:
            await network.close()


def pays(address: str, tx_hash: str = "b" * 64, satoshi: int = 100_000, *, is_confirmed: bool = False) -> Seen:
    return Seen(tx_hash, (("d" * 64, 0),), ((address, satoshi),), TIP if is_confirmed else None)


def requests(watch: Watch) -> int:
    return sum(count for kind, count in watch.provider.asked.items() if kind not in {"track", "ping"})


async def test_80_addresses_are_read_in_turn_without_more_than_one_request_in_two_and_a_half_seconds() -> None:
    async with watching() as watch:
        addresses = watch.addresses(MOST_SWAPS)
        first_round = [await watch.look(addresses) for _ in range(MOST_SWAPS // BITCOIN.reads_at_once)]

        assert [reading.is_complete for reading in first_round] == [False] * (len(first_round) - 1) + [True]
        assert first_round[-1].age_seconds == (len(first_round) - 1) * PASS_SECONDS

        watch.provider.asked.clear()
        ages = [(await watch.look(addresses)).age_seconds for _ in range(HOUR // PASS_SECONDS)]

        assert max(ages) <= MOST_SWAPS / BITCOIN.reads_at_once * PASS_SECONDS
        assert watch.provider.asked["address"] <= HOUR / PASS_SECONDS * BITCOIN.reads_at_once
        assert requests(watch) <= HOUR / PASS_SECONDS * BITCOIN.reads_at_once + HOUR / BITCOIN.tip_seconds


async def test_one_address_is_read_once_in_two_minutes_and_nothing_but_the_newest_block_without_any() -> None:
    async with watching() as watch:
        [address] = watch.addresses(1)

        for _ in range(HOUR // PASS_SECONDS):
            assert (await watch.look([address])).is_complete

        assert watch.provider.asked["address"] == HOUR / BITCOIN.reread_seconds
        assert watch.provider.asked["blocks"] == HOUR / BITCOIN.tip_seconds
        watch.provider.asked.clear()

        for _ in range(HOUR // PASS_SECONDS):
            assert (await watch.look([])).is_complete

        assert requests(watch) == watch.provider.asked["blocks"] == HOUR / BITCOIN.tip_seconds


async def test_a_refusal_slows_the_reads_down_and_is_an_outage_only_when_it_lasts() -> None:
    async with watching() as watch:
        addresses = watch.addresses(4)
        await watch.look(addresses)
        assert (await watch.look(addresses)).is_complete
        watch.ticks.now += BITCOIN.reread_seconds
        watch.provider.failure = lambda _path: web.Response(status=429)
        watch.provider.asked.clear()
        started_at = watch.ticks.now

        while watch.ticks.now - started_at < BITCOIN.patience_seconds:
            reading = await watch.look(addresses)
            assert (reading.is_current, reading.is_complete) == (None, True)
            assert reading.age_seconds >= BITCOIN.reread_seconds

        with pytest.raises(ProviderUnavailableError):
            await watch.look(addresses)

        assert requests(watch) <= 5

        watch.provider.failure = None
        watch.ticks.now += BITCOIN.longest_pause_seconds
        reading = await watch.look(addresses)
        assert reading.is_current


async def test_an_address_the_provider_does_not_answer_about_stops_only_the_closing() -> None:
    async with watching() as watch:
        addresses = watch.addresses(4)
        watch.show(*(pays(address, digit * 64) for address, digit in zip(addresses, "1234", strict=True)))
        watch.provider.failure = lambda path: web.Response(status=400, text="no") if addresses[0] in path else None
        readings = [await watch.look(addresses) for _ in range(3)]

        assert {deposit.address for reading in readings for deposit in reading.deposits} == {*addresses[1:]}
        assert not any(reading.is_complete for reading in readings)


async def test_after_a_long_outage_the_read_is_as_old_as_its_oldest_answer() -> None:
    async with watching() as watch:
        addresses = watch.addresses(6)

        for _ in range(3):
            await watch.look(addresses)

        watch.ticks.now += 2 * HOUR
        ages = [(await watch.look(addresses)).age_seconds for _ in range(3)]

        assert min(ages[:2]) >= 2 * HOUR
        assert ages[2] <= 2 * PASS_SECONDS


class StageTicks(Ticks):
    def __init__(self, stage: Stage) -> None:
        super().__init__()
        self._stage = stage

    @override
    def __call__(self) -> float:
        return self._stage.clock.now.timestamp()


async def test_deposits_made_during_an_outage_are_found_before_the_swaps_without_one_expire(stage: Stage) -> None:
    async with watching(ticks=StageTicks(stage)) as watch, stage.copy(BTC=watch.network) as copy:
        swaps = [await stage.create(**BTC_TO_ETH) for _ in range(7)]
        await copy.find_deposits("BTC")
        watch.provider.failure = lambda _path: web.Response(status=503)
        paid = [pays(swap["deposit_address"], str(index) * 64, 30_000, is_confirmed=True) for index, swap in enumerate(swaps[:6])]
        watch.show(*paid)

        for _ in range(4):
            stage.clock.advance(HOUR)

            with contextlib.suppress(ProviderUnavailableError):
                await copy.find_deposits("BTC")

        assert {await stage.status(swap) for swap in swaps} == {"waiting_deposit"}
        watch.provider.failure = None
        stage.clock.advance(BITCOIN.longest_pause_seconds)

        for _ in range(4):
            assert await stage.status(swaps[6]) == "waiting_deposit"
            stage.clock.advance(PASS_SECONDS)
            await copy.find_deposits("BTC")

    assert [await stage.status(swap) for swap in swaps] == ["paying_out"] * 6 + ["expired"]


async def test_a_new_copy_closes_nothing_before_it_has_read_every_address() -> None:
    async with watching() as watch:
        addresses = watch.addresses(5)
        watch.cursor = "bitcoin:another copy:7"

        assert [(await watch.look(addresses)).is_complete for _ in range(3)] == [False, False, True]
        assert not (await watch.look([*addresses, watch.network.deposit_address(6), watch.network.deposit_address(7), SOMEBODY])).is_complete


async def test_a_deposit_is_told_again_until_its_cursor_was_saved() -> None:
    async with watching() as watch:
        [address] = watch.addresses(1)
        watch.show(pays(address))
        deposit = Deposit(address, "b" * 64, AMOUNT)

        first = await watch.look([address])
        watch.cursor = "bitcoin:another copy:1"
        again = await watch.look([address])
        saved = await watch.look([address])

        assert (first.deposits, again.deposits, saved.deposits) == ([deposit], [deposit], [])


async def test_a_cursor_of_the_in_memory_network_is_refused() -> None:
    async with watching() as watch:
        with pytest.raises(OtherNetworkDataError):
            await watch.network.find_deposits(unpaid(), "12")


async def listening_to(watch: Watch, addresses: Sequence[str]) -> bool:
    return any(sorted(tracked) == sorted(addresses) for tracked in watch.provider.listeners.values())


async def test_news_is_read_first_but_never_stops_the_other_addresses() -> None:
    async with watching(replace(BITCOIN, listen_seconds=0.01)) as watch:
        addresses = watch.addresses(12)

        for _ in range(6):
            await watch.look(addresses)

        await eventually(lambda: listening_to(watch, addresses))
        watch.show(pays(addresses[7], is_confirmed=True))
        await watch.provider.tell([addresses[7]])
        await asyncio.sleep(0.05)
        assert [deposit.address for deposit in (await watch.look(addresses)).deposits] == [addresses[7]]

        ages: list[float] = []

        for _ in range(100):
            await watch.provider.tell(addresses[:6])
            await asyncio.sleep(0.005)
            ages.append((await watch.look(addresses)).age_seconds)

        assert max(ages) <= BITCOIN.reread_seconds + len(addresses) * PASS_SECONDS


async def test_the_connection_follows_the_addresses_and_comes_back_when_it_breaks_or_falls_silent() -> None:
    settings = replace(BITCOIN, call_seconds=0.3, listen_seconds=0.01, ping_seconds=0.1, reconnect_seconds=0.01)

    async with watching(settings) as watch:
        addresses = watch.addresses(3)
        await watch.look(addresses[:2])
        await eventually(lambda: listening_to(watch, addresses[:2]))
        await watch.look(addresses)
        await eventually(lambda: listening_to(watch, addresses))
        await asyncio.sleep(3 * settings.call_seconds)
        assert watch.provider.connections == 1
        assert watch.provider.asked["ping"] >= 3

        for socket in [*watch.provider.listeners]:
            await socket.close()

        await eventually(lambda: listening_to(watch, addresses))
        assert watch.provider.connections == 2

        watch.provider.tells_news = False

        async def is_connected_again() -> bool:
            return watch.provider.connections >= 3

        await eventually(is_connected_again)


async def test_a_lost_payment_is_asked_about_often_at_first_and_then_rarely() -> None:
    async with watching() as watch:
        watch.show(pays(SOMEBODY, SENT.tx_hash))

        for _ in range(12):
            assert await watch.network.tx_state(SENT) == TxState(TxKind.PENDING)
            await watch.network.broadcast(SENT)
            watch.ticks.now += PASS_SECONDS

        assert watch.provider.asked["send"] == 0
        assert watch.provider.asked["tx"] == 12 * PASS_SECONDS / BITCOIN.answer_seconds

        watch.show()
        watch.ticks.now += BITCOIN.answer_seconds
        watch.provider.asked.clear()

        for _ in range(int(BITCOIN.doubt_seconds) // PASS_SECONDS):
            assert await watch.network.tx_state(SENT) == TxState(TxKind.UNKNOWN)
            watch.ticks.now += PASS_SECONDS

        assert watch.provider.asked["tx"] == 2 * BITCOIN.doubt_seconds / PASS_SECONDS
        watch.provider.asked.clear()

        for _ in range(HOUR // PASS_SECONDS):
            await watch.network.tx_state(SENT)
            watch.ticks.now += PASS_SECONDS

        assert watch.provider.asked["tx"] == pytest.approx(2 * HOUR / BITCOIN.lost_answer_seconds, abs=4)


@pytest.mark.parametrize(
    ("said", "is_refused"),
    [
        ('{"code":-26,"message":"min relay fee not met, 100 < 141"}', True),
        ('{"code":-26,"message":"insufficient fee, rejecting replacement"}', True),
        ('{"code":-25,"message":"bad-txns-inputs-missingorspent"}', False),
        ('{"code":-27,"message":"Transaction already in block chain"}', False),
        ('{"code":-27,"message":"Transaction outputs already in utxo set"}', False),
        ('{"code":-26,"message":"txn-already-in-mempool"}', False),
    ],
)
async def test_a_refusal_is_told_only_when_the_transaction_cannot_have_gone_through(said: str, *, is_refused: bool) -> None:
    async with watching() as watch:
        watch.provider.failure = lambda _path: web.Response(status=400, text=f"sendrawtransaction RPC error: {said}")

        for _ in range(3):
            if is_refused:
                with pytest.raises(RejectedError):
                    await watch.network.broadcast(SENT)
            else:
                await watch.network.broadcast(SENT)

        assert watch.provider.asked["send"] == 1


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (404, "Not found"),
        (404, "<html>nginx</html>"),
        (503, ""),
        (200, "<html>"),
        (200, '{"txid": "0"}'),
        (400, "nothing about the transaction"),
    ],
)
async def test_an_unclear_answer_says_nothing_about_a_payment(status: int, text: str) -> None:
    async with watching() as watch:
        watch.provider.failure = lambda _path: web.Response(status=status, text=text)

        with pytest.raises(ProviderUnavailableError):
            await watch.network.tx_state(SENT)

        watch.ticks.now += HOUR

        with pytest.raises(ProviderUnavailableError):
            await watch.network.deposit_state(Deposit("an address", SENT.tx_hash, Decimal(1)))


async def test_an_answer_about_another_transaction_is_not_believed() -> None:
    async with watching() as watch:
        other = f'{{"txid": "{"e" * 64}", "vin": [], "vout": [], "status": {{"confirmed": true}}}}'
        watch.provider.failure = lambda _path: web.Response(text=other)

        with pytest.raises(ProviderUnavailableError, match="instead of"):
            await watch.network.tx_state(SENT)
