import json
import random
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from paid_from import PaidFrom
from scripted_ledger import ScriptedLedger
from scripted_provider import API_KEY, SILENCE, ScriptedProvider, scripted_provider
from scripted_reader import started_reader

from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.provider import SolanaProvider
from cambista.chains.sol.saved_progress import AddressProgress, Mark, SavedProgress
from cambista.config import DEPOSIT_LIMITS, SOLANA

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator

    from cambista.chains.base import Deposit, Reading
    from cambista.config import SolanaConfig

pytestmark = pytest.mark.anyio

HONEST = 20_000_000
LARGE = to_lamports(SOLANA.large_transfer)
OTHERS = [f"other{number}" for number in range(7)]
MANY_READS = 300
HALF = 0.5


class Watching:
    def __init__(self, provider: ScriptedProvider, ledger: ScriptedLedger, config: SolanaConfig) -> None:
        self.provider = provider
        self.ledger = ledger
        self.payments: defaultdict[str, set[str]] = defaultdict(set)
        self.cursor = json.dumps({"slot": ledger.slot, "addresses": {}})
        self.found: list[Deposit] = []
        self.is_complete = False
        self._config = config
        self._asked = SolanaProvider(f"{provider.url}/{API_KEY}", config.call_seconds)
        self.restart()

    def restart(self) -> None:
        self._reader = started_reader(self._asked, self._config)

    def refund(self, address: str, lamports: int, slot: int | None = None) -> str:
        signature = self.ledger.move(address, -lamports, slot)
        self.payments[address].add(signature)

        return signature

    async def read(self, *addresses: str) -> Reading:
        reading = await self._reader.read(PaidFrom({address: self.payments[address] for address in addresses}), self.cursor)
        self.cursor, self.is_complete = reading.cursor, reading.is_complete
        self.found += reading.deposits

        return reading

    async def read_to_the_end(self, *addresses: str, restarts: bool = False) -> int:
        for number in range(1, MANY_READS):
            if (await self.read(*addresses)).is_complete:
                return number

            if restarts:
                self.restart()

        pytest.fail("The reads never ended")

    async def requests_for(self, *addresses: str) -> Counter[str]:
        self.provider.asked.clear()
        await self.read(*addresses)

        return self.provider.asked.copy()

    def found_at(self, address: str) -> list[str]:
        return [deposit.tx_hash for deposit in self.found if deposit.address == address]

    async def close(self) -> None:
        await self._asked.close()


@asynccontextmanager
async def watching_with(config: SolanaConfig, delay_seconds: float = 0) -> AsyncGenerator[Watching]:
    ledger = ScriptedLedger(1000)

    async with scripted_provider(ledger.answers) as provider:
        provider.delay_seconds = delay_seconds
        watching = Watching(provider, ledger, config)

        yield watching

        await watching.close()


@pytest.fixture
async def watching() -> AsyncIterator[Watching]:
    async with watching_with(SOLANA) as watching:
        yield watching


async def test_hundreds_of_transfers_in_one_slot_hold_back_no_other_address_on_a_slow_provider() -> None:
    async with watching_with(SOLANA, delay_seconds=0.1) as watching:
        flood = watching.ledger.flood("flooded", 400)
        paid = {address: watching.ledger.move(address, HONEST) for address in OTHERS}
        reading = await watching.read("flooded", *OTHERS)

        assert {deposit.address: deposit.tx_hash for deposit in reading.deposits if deposit.address != "flooded"} == paid
        assert not reading.is_complete
        assert await watching.read_to_the_end("flooded", *OTHERS) <= 5
        assert watching.found_at("flooded") == flood[: SOLANA.small_transfers]


async def test_every_read_gets_further_in_a_history_too_long_for_one_read_also_after_restarts() -> None:
    async with watching_with(SOLANA) as watching:
        watching.ledger.flood("flooded", 12_000, slots=300)
        honest = watching.ledger.move("flooded", HONEST)
        watching.ledger.flood("flooded", 12_000, slots=1)
        other = watching.ledger.move("other", HONEST)
        await watching.read("flooded", "other")
        assert watching.found_at("other") == [other]

        await watching.read_to_the_end("flooded", "other", restarts=True)
        assert honest in watching.found_at("flooded")
        assert len(watching.found) == SOLANA.small_transfers + 2


@pytest.mark.parametrize("before", [0, 1, 199, 399, 400])
@pytest.mark.parametrize("program", ["system", "other"], ids=["transfers", "transfers of a program"])
async def test_a_deposit_anywhere_in_a_flood_of_one_slot_is_found(watching: Watching, before: int, program: str) -> None:
    for number in range(401):
        watching.ledger.move("flooded", HONEST if number == before else 1, 1001, "system" if number == before else program)

    await watching.read_to_the_end("flooded", restarts=True)
    amounts = {deposit.tx_hash: deposit.amount for deposit in watching.found}
    assert amounts[f"flooded-{before}"] == from_lamports(HONEST)


async def test_a_deposit_of_any_size_is_found_among_transactions_that_only_mention_the_address(watching: Watching) -> None:
    watching.ledger.flood("mentioned", 1500, lamports=0, slots=3)
    small = watching.ledger.move("mentioned", 7)
    watching.ledger.flood("mentioned", 1500, lamports=0, slots=3)
    await watching.read_to_the_end("mentioned")

    assert watching.found_at("mentioned") == [small]


async def test_the_oldest_deposit_is_told_first(watching: Watching) -> None:
    watching.ledger.flood("flooded", 700, lamports=0)
    deposits = [watching.ledger.move("flooded", HONEST + number) for number in range(3)]
    watching.ledger.flood("flooded", 1700, lamports=0)
    await watching.read_to_the_end("flooded")

    assert watching.found_at("flooded") == deposits


async def test_one_read_keeps_to_its_limits_of_requests_and_never_costs_more_for_a_longer_flood(watching: Watching) -> None:
    flooded = [f"flooded{number}" for number in range(5)]

    for address in flooded:
        watching.ledger.flood(address, 3000, lamports=LARGE)

    start = watching.cursor
    alone = await watching.requests_for(flooded[0])
    watching.cursor = start
    together = await watching.requests_for(*flooded)

    assert alone.total() == SOLANA.requests_for_address + 1
    assert together.total() == SOLANA.requests_for_read + 1


async def test_small_transfers_cost_nothing_once_there_were_too_many_of_them(watching: Watching, caplog: pytest.LogCaptureFixture) -> None:
    for _ in range(SOLANA.small_transfers):
        watching.ledger.move("flooded", 1)
        assert (await watching.read("flooded")).is_complete

    assert len(watching.found) == SOLANA.small_transfers
    assert "only changes of at least 0.001 SOL" in caplog.text

    for _ in range(5):
        watching.ledger.flood("flooded", 50)
        assert await watching.requests_for("flooded") == Counter({"getMultipleAccounts": 1})

    honest = watching.ledger.move("flooded", LARGE)
    assert (await watching.read("flooded")).is_complete
    assert watching.found_at("flooded")[SOLANA.small_transfers :] == [honest]


async def test_an_address_with_too_many_deposits_is_set_aside_with_an_error_in_the_log(watching: Watching, caplog: pytest.LogCaptureFixture) -> None:
    watching.ledger.flood("flooded", SOLANA.deposits_for_address + 5, lamports=HONEST, slots=5)
    await watching.read_to_the_end("flooded")
    assert len(watching.found) == SOLANA.deposits_for_address
    assert [record.levelname for record in caplog.records if "until somebody sends it back" in record.message] == ["ERROR"]

    watching.ledger.flood("flooded", 5, lamports=HONEST)
    assert await watching.requests_for("flooded") == Counter({"getMultipleAccounts": 1})
    assert len(watching.found) == SOLANA.deposits_for_address


@pytest.mark.parametrize("small", [0, 1])
async def test_a_payment_out_of_a_flooded_address_hides_no_deposit_of_the_same_amount(watching: Watching, small: int) -> None:
    first = watching.ledger.move("flooded", HONEST)
    watching.ledger.flood("flooded", 40, lamports=small, slots=40)
    await watching.read_to_the_end("flooded")

    watching.ledger.flood("flooded", 300, lamports=small)
    second = watching.ledger.move("flooded", HONEST)
    watching.ledger.flood("flooded", 300, lamports=small)
    watching.refund("flooded", HONEST)
    watching.ledger.flood("flooded", 1500, lamports=small)
    await watching.read_to_the_end("flooded")

    assert [tx for tx in watching.found_at("flooded") if tx in {first, second}] == [first, second]


@pytest.mark.parametrize("more", [0, LARGE - 100_000, LARGE])
@pytest.mark.parametrize(
    ("small", "mentions"), [(0, 0), (0, 5), (0, 300), (SOLANA.small_transfers - 1, 0), (SOLANA.small_transfers, 0), (SOLANA.small_transfers, 300)]
)
async def test_the_same_amount_sent_again_after_a_refund_is_found_by_a_reader_that_saw_nothing_else(
    watching: Watching, small: int, mentions: int, more: int
) -> None:
    first = watching.ledger.move("address", HONEST)
    dust = watching.ledger.flood("address", small, slots=max(small, 1))
    second = watching.ledger.move("address", HONEST)
    await watching.read_to_the_end("address")
    watching.refund("address", HONEST)
    watching.ledger.flood("address", mentions, lamports=0)
    third = watching.ledger.move("address", HONEST + more)
    watching.restart()
    await watching.read_to_the_end("address")

    assert watching.found_at("address") == [first, *dust, second, third]


async def test_a_refund_in_the_slot_where_a_read_stopped_hides_no_deposit_after_it(watching: Watching) -> None:
    before = watching.ledger.flood("address", SOLANA.small_transfers)
    stop = watching.ledger.move("address", HONEST)
    slot = watching.ledger.slot
    refund = watching.refund("address", HONEST, slot)
    deposit = watching.ledger.move("address", HONEST, slot)
    mark = AddressProgress(Mark(HONEST + len(before), slot, stop), small_transfers=len(before))
    watching.cursor = SavedProgress(slot, {"address": mark}).cursor
    await watching.read_to_the_end("address")

    assert watching.found_at("address") == [deposit]
    assert SavedProgress.read(watching.cursor).addresses["address"].payments == (refund,)


async def test_a_refund_saved_and_sent_while_the_balances_are_on_their_way_hides_no_deposit(watching: Watching) -> None:
    watching.ledger.flood("address", SOLANA.small_transfers)
    first = watching.ledger.move("address", HONEST)
    await watching.read_to_the_end("address")
    again: list[str] = []

    def accounts_after_a_refund(asked: list[str], question: object) -> object:
        watching.refund("address", HONEST)
        again.append(watching.ledger.move("address", HONEST))

        return watching.ledger.accounts(asked, question)

    watching.provider.answers["getMultipleAccounts"] = accounts_after_a_refund
    assert (await watching.read("address")).is_complete
    assert len(again) == 1
    assert watching.found_at("address")[SOLANA.small_transfers :] == [first, *again]


@pytest.mark.parametrize("small", [0, SOLANA.small_transfers])
async def test_a_refund_that_is_not_in_the_network_costs_one_request_until_it_is_dead_and_holds_no_read_back(watching: Watching, small: int) -> None:
    watching.ledger.flood("address", small)
    watching.ledger.move("address", HONEST)
    await watching.read_to_the_end("address")
    watching.payments["address"].add("not sent yet")

    for _ in range(3):
        watching.ledger.slot += 1
        assert await watching.requests_for("address") == Counter({"getMultipleAccounts": 1, "getSignaturesForAddress": 1})
        assert watching.is_complete

    watching.payments["address"].clear()
    watching.ledger.slot += 1
    assert await watching.requests_for("address") == Counter({"getMultipleAccounts": 1})


async def test_an_address_costs_nothing_more_once_its_refunds_were_seen(watching: Watching) -> None:
    watching.ledger.move("address", HONEST)
    await watching.read_to_the_end("address")
    refunds: list[str] = []

    for _ in range(2):
        refunds.append(watching.refund("address", HONEST // 4))
        await watching.read_to_the_end("address")

    watching.restart()
    watching.ledger.slot += 1

    assert await watching.requests_for("address") == Counter({"getMultipleAccounts": 1})
    assert SavedProgress.read(watching.cursor).addresses["address"].payments == tuple(refunds)


async def test_a_refund_found_by_the_other_copy_is_passed_also_when_the_address_is_empty_again(watching: Watching) -> None:
    await watching.read("address")
    before = watching.cursor
    deposit = watching.ledger.move("address", HONEST)
    await watching.read("address")
    refund = watching.refund("address", HONEST)
    watching.cursor = before
    await watching.read_to_the_end("address")
    watching.ledger.slot += 1

    assert watching.found_at("address") == [deposit, deposit]
    assert SavedProgress.read(watching.cursor).addresses["address"].payments == (refund,)
    assert await watching.requests_for("address") == Counter({"getMultipleAccounts": 1})


async def test_a_refund_that_failed_in_a_block_is_seen_too(watching: Watching) -> None:
    watching.ledger.move("address", HONEST)
    await watching.read_to_the_end("address")
    watching.payments["address"].add(watching.ledger.move("address", -HONEST, err="InsufficientFunds"))
    later = watching.ledger.move("address", HONEST)
    await watching.read_to_the_end("address")
    watching.ledger.slot += 1

    assert await watching.requests_for("address") == Counter({"getMultipleAccounts": 1})
    assert watching.found_at("address")[1:] == [later]


def test_an_address_is_searched_for_every_deposit_that_counts_for_its_swap() -> None:
    counted = 1 + DEPOSIT_LIMITS.further_deposits

    assert SOLANA.small_transfers >= counted
    assert SOLANA.deposits_for_address > counted


@pytest.mark.parametrize("lamports", [LARGE - 1, LARGE])
@pytest.mark.parametrize("together", [1, 1 + DEPOSIT_LIMITS.further_deposits])
async def test_every_deposit_that_counts_is_found_also_when_the_earlier_ones_were_returned(watching: Watching, lamports: int, together: int) -> None:
    deposits: list[str] = []

    while len(deposits) <= DEPOSIT_LIMITS.further_deposits:
        found = [watching.ledger.move("address", lamports) for _ in range(together)]
        await watching.read_to_the_end("address")
        deposits += found

        for _ in found:
            watching.refund("address", lamports)

        watching.ledger.flood("address", 7, lamports=0)
        await watching.read_to_the_end("address")

    assert watching.found_at("address") == deposits


async def test_an_address_that_is_not_watched_any_more_leaves_the_cursor_and_holds_nothing_back(watching: Watching) -> None:
    watching.ledger.flood("flooded", 9000, lamports=LARGE)
    honest = watching.ledger.move("honest", HONEST)
    assert not (await watching.read("flooded", "honest")).is_complete
    assert set(SavedProgress.read(watching.cursor).addresses) == {"flooded", "honest"}

    assert await watching.requests_for("honest") == Counter({"getMultipleAccounts": 1})
    assert (watching.is_complete, watching.found_at("honest")) == (True, [honest])
    assert set(SavedProgress.read(watching.cursor).addresses) == {"honest"}

    assert await watching.requests_for() == Counter()
    assert (watching.is_complete, SavedProgress.read(watching.cursor).addresses) == (True, {})

    later = watching.ledger.move("new", HONEST)
    assert (await watching.read("new")).is_complete
    assert watching.found_at("new") == [later]


async def test_large_deposits_and_mentions_do_not_make_small_ones_overlooked(watching: Watching) -> None:
    deposits: list[str] = []

    for _ in range(SOLANA.small_transfers + 1):
        watching.ledger.flood("address", 1, lamports=0)
        deposits.append(watching.ledger.move("address", LARGE))
        await watching.read_to_the_end("address")

    deposits += [watching.ledger.move("address", 1)]
    await watching.read_to_the_end("address")

    assert watching.found_at("address") == deposits


async def test_transfers_that_keep_coming_during_a_read_do_not_hide_the_older_ones() -> None:
    async with watching_with(replace(SOLANA, signatures_at_once=2)) as watching:
        deposit = watching.ledger.move("flooded", HONEST)
        seen = watching.ledger.accounts(["clock", "flooded"], None)
        watching.ledger.flood("flooded", 7)
        watching.provider.answers["getMultipleAccounts"] = seen

        assert (await watching.read("flooded")).is_complete
        assert watching.found_at("flooded") == [deposit]


async def test_a_started_search_goes_on_whatever_the_balance_says(watching: Watching) -> None:
    first = watching.ledger.move("address", 1)
    await watching.read("address")
    as_before = watching.ledger.accounts(["clock", "address"], None)
    second = watching.ledger.move("address", HONEST)
    watching.ledger.flood("address", 6000, lamports=0)
    assert not (await watching.read("address")).is_complete

    watching.provider.answers["getMultipleAccounts"] = {**as_before, "context": {"slot": watching.ledger.slot}}

    for _ in range(5):
        assert not (await watching.read("address")).is_complete

    assert watching.found_at("address") == [first, second]


async def test_a_long_history_gets_further_also_when_it_does_not_explain_the_balance_yet(watching: Watching) -> None:
    watching.ledger.move("address", HONEST)
    watching.ledger.flood("address", 50, lamports=0)
    told = watching.ledger.accounts(["clock", "address"], None)
    told["value"][1]["lamports"] += 1
    watching.provider.answers["getMultipleAccounts"] = told

    for _ in range(3):
        assert not (await watching.read("address")).is_complete

    assert SavedProgress.read(watching.cursor).addresses["address"].reached.slot == watching.ledger.slot


async def test_an_address_that_gives_no_answer_frees_its_place_during_the_same_read() -> None:
    config = replace(SOLANA, histories_at_once=1, address_seconds=0.2, call_seconds=5)

    async with watching_with(config) as watching:
        watching.ledger.unreadable["silent"] = SILENCE
        watching.ledger.move("silent", HONEST)
        honest = watching.ledger.move("honest", HONEST)
        await watching.read("silent", "honest")

    assert watching.found_at("honest") == [honest]


async def test_addresses_that_give_no_answer_take_turns_with_the_others() -> None:
    config = replace(SOLANA, histories_at_once=2, address_seconds=0.2, call_seconds=0.5)
    silent = [f"silent{number}" for number in range(6)]

    async with watching_with(config) as watching:
        watching.ledger.unreadable |= dict.fromkeys(silent, SILENCE)

        for address in silent:
            watching.ledger.move(address, HONEST)

        for _ in range(3):
            await watching.read(*silent)

        honest = watching.ledger.move("honest", HONEST)
        reading = await watching.read(*silent, "honest")

    assert [deposit.tx_hash for deposit in reading.deposits] == [honest]


async def test_an_address_waits_for_its_turn_no_longer_than_one_round(watching: Watching) -> None:
    greedy = [f"greedy{number}" for number in range(9)]

    for address in greedy:
        watching.ledger.flood(address, 3000, lamports=LARGE)

    honest = {address: watching.ledger.move(address, HONEST) for address in OTHERS}

    for _ in range(6):
        await watching.read(*greedy, *OTHERS)

    assert {address: watching.found_at(address) for address in OTHERS} == {address: [tx] for address, tx in honest.items()}


def live_on(watching: Watching, chance: random.Random, address: str, refunded: set[str]) -> list[str]:
    ledger = watching.ledger
    expected: list[str] = []

    for _ in range(chance.randrange(1, 6)):
        ledger.slot += chance.randrange(3)
        same_slot = None if not expected or chance.random() < HALF else ledger.slot
        kind = chance.choice(["deposit", "mentions", "program", "failed", "refund"])

        if kind == "deposit":
            expected.append(ledger.move(address, chance.randrange(LARGE, 50 * LARGE), same_slot))
        elif kind == "mentions":
            ledger.flood(address, chance.randrange(1, 60), lamports=0, slots=chance.randrange(1, 9))
        elif kind == "program":
            ledger.move(address, chance.randrange(LARGE, 9 * LARGE), program="other")
        elif kind == "failed":
            ledger.move(address, LARGE, err="InsufficientFunds")
        else:
            for deposit in watching.found:
                if deposit.address == address and deposit.tx_hash not in refunded:
                    refunded.add(deposit.tx_hash)
                    watching.refund(address, to_lamports(deposit.amount))
                    break

    return expected


@pytest.mark.parametrize("seed", range(40))
async def test_a_random_history_gives_every_deposit_once_and_in_order(seed: int) -> None:
    chance = random.Random(seed)  # noqa: S311 - only shapes the test data
    config = replace(
        SOLANA,
        signatures_at_once=chance.randrange(2, 40),
        transactions_one_by_one=chance.randrange(1, 12),
        requests_for_address=chance.randrange(3, 12),
        small_transfers=chance.choice([0, 10]),
        deposits_for_address=1000,
    )

    async with watching_with(config) as watching:
        expected: dict[str, list[str]] = {"one": [], "two": []}
        refunded: set[str] = set()

        for _ in range(6):
            for address in expected:
                expected[address] += live_on(watching, chance, address, refunded)

            for _ in range(chance.randrange(4)):
                await watching.read(*expected)

        await watching.read_to_the_end(*expected, restarts=True)
        assert {address: watching.found_at(address) for address in expected} == expected
