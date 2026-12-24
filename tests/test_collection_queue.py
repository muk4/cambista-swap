import asyncio
from decimal import Decimal
from typing import TYPE_CHECKING, override

import asyncpg
import pytest
from collecting import AFTER_THE_WATCH, COLLECTIONS, DAY, collected, end_the_watch, wait_until_given_up, watched_to_the_end
from database_session import session
from deposit_steps import finished
from failing_payments import HOUR, MINUTE
from interfering_network import InterferingNetwork
from stage import wait_until_blocked
from swapping import SOL_TO_ETH
from vanishing_deposits import detected

from cambista.config import DEPOSIT_LIMITS
from cambista.db.payments import read_ledger

if TYPE_CHECKING:
    from stage import Copy, Stage

    from cambista.chains.base import SignedTx, Transfer

pytestmark = pytest.mark.anyio

WHOLE = Decimal("0.0099")
SAVE_A_DEPOSIT_OF_THE_FIRST_SWAP = """
    INSERT INTO deposits (swap_id, tx_hash, amount, is_main, state, confirmations, detected_at)
    SELECT id, 'another', 0.3, false, 'pending', 0, now() FROM swaps WHERE deposit_index = 1
"""
QUEUE_A_COLLECTION_OF_THE_SECOND_SWAP = """
    WITH queued AS (
        INSERT INTO payments (kind, swap_id, asset, to_address, amount, status)
        SELECT 'sweep', id, 'ETH', 'payout', 0.01, 'queued' FROM swaps WHERE deposit_index = 2 RETURNING id, swap_id
    )
    INSERT INTO collections (swap_id, payment_id, tried_at) SELECT swap_id, id, now() FROM queued
"""


class SilentAboutTheFirst(InterferingNetwork):
    silent_call = ""

    @override
    async def balance(self, address: str) -> Decimal:
        self._keep_silent("balance", address)

        return await super().balance(address)

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        self._keep_silent("sign", self.deposit_address(transfer.from_index or 0))

        return await super().sign(transfer)

    def _keep_silent(self, call: str, address: str) -> None:
        if (call, address) == (self.silent_call, self.deposit_address(1)):
            message = "no answer"
            raise ConnectionError(message)


@pytest.mark.parametrize("call", ["balance", "sign"])
async def test_an_address_the_network_never_answers_about_does_not_hold_back_the_others(stage: Stage, call: str) -> None:
    network = SilentAboutTheFirst(stage.networks["ETH"])
    network.silent_call = call

    async with stage.copy(ETH=network) as copy:
        swaps: list[dict[str, str]] = []

        for _ in range(3):
            swaps.append(await finished(stage, copy))
            stage.clock.advance(1)

        await copy.find_deposits()
        stage.clock.advance(AFTER_THE_WATCH)

        for _ in range(12):
            await asyncio.gather(copy.find_deposits(), return_exceptions=True)
            await copy.pay_out("ETH")
            stage.networks["ETH"].mine(6)

        assert [stage.networks["ETH"].held(swap["deposit_address"]) for swap in swaps] == [Decimal("0.01"), 0, 0]

        network.silent_call = ""
        stage.clock.advance(HOUR)

        for _ in range(4):
            await asyncio.gather(copy.find_deposits(), return_exceptions=True)
            await copy.pay_out("ETH")
            stage.networks["ETH"].mine(6)

    assert collected(stage) == [WHOLE] * 3


@pytest.mark.parametrize("status", ["queued", "retry_wait"])
async def test_a_collection_that_was_not_sent_for_a_day_is_not_queued_again(stage: Stage, copy: Copy, status: str) -> None:
    await watched_to_the_end(stage, copy)

    if status == "retry_wait":
        stage.networks["ETH"].refused_addresses.add(stage.networks["ETH"].payout_address())
        await copy.pay_out("ETH")
        stage.networks["ETH"].refused_addresses.clear()

    stage.clock.advance(DAY + MINUTE)
    await copy.find_deposits()
    assert await stage.column(COLLECTIONS) == [status]


@pytest.mark.parametrize("received", ["0.0099", "0.0101"])
async def test_only_what_the_main_deposit_brought_is_taken_while_another_one_may_come_back(stage: Stage, copy: Copy, received: str) -> None:
    swap = await stage.create()
    stage.deposit(swap, received)
    await stage.finish(copy)
    lost = await detected(stage, copy, swap, "0.3")
    stage.networks["ETH"].forget(lost)
    await wait_until_given_up(stage)
    stage.networks["ETH"].bring_back(lost)
    stage.networks["ETH"].mine(6)
    await stage.finish(copy)

    assert stage.networks["ETH"].held(swap["deposit_address"]) == Decimal("0.3")


async def test_a_collection_of_one_network_does_not_hold_back_the_other(stage: Stage, copy: Copy) -> None:
    await finished(stage, copy)
    stage.deposit(await stage.create(**SOL_TO_ETH))
    await stage.finish(copy)
    await copy.work()
    stage.clock.advance(AFTER_THE_WATCH)
    await copy.find_deposits("ETH")
    await copy.find_deposits("SOL")

    assert await stage.column("SELECT asset FROM payments WHERE kind = 'sweep' AND status = 'queued' ORDER BY asset") == ["ETH", "SOL"]


@pytest.mark.parametrize(
    ("lock", "write"),
    [
        ("SELECT 1 FROM swaps ORDER BY deposit_index LIMIT 1 FOR UPDATE", SAVE_A_DEPOSIT_OF_THE_FIRST_SWAP),
        ("SELECT 1 FROM chain_state WHERE asset = 'ETH' FOR UPDATE", QUEUE_A_COLLECTION_OF_THE_SECOND_SWAP),
    ],
    ids=["saving a deposit", "queueing another collection"],
)
async def test_a_collection_waits_for_what_another_copy_is_saving(stage: Stage, copy: Copy, eth: InterferingNetwork, lock: str, write: str) -> None:
    await finished(stage, copy)
    stage.clock.advance(1)
    await finished(stage, copy)
    await copy.find_deposits()
    stage.clock.advance(AFTER_THE_WATCH)

    async with session(stage.database_url) as other_copy:
        saving = other_copy.transaction()

        async def start_saving() -> None:
            await saving.start()
            await other_copy.execute(lock)
            await other_copy.execute(write)

            is_started.set()

        is_started = asyncio.Event()
        eth.after["balance"] = start_saving
        collecting = asyncio.create_task(copy.find_deposits())
        await is_started.wait()
        await wait_until_blocked(other_copy, collecting)
        await saving.commit()
        await collecting

    assert await stage.column("SELECT deposit_index FROM collections JOIN swaps ON swaps.id = swap_id") == ([2] if "collections" in write else [])


async def test_a_pass_reads_no_more_rows_after_more_finished_swaps(stage: Stage, copy: Copy, monkeypatch: pytest.MonkeyPatch) -> None:
    rows: list[int] = []
    fetch = asyncpg.Connection.fetch

    async def counted(self: asyncpg.Connection, query: str, *values: object) -> list[asyncpg.Record]:
        found = await fetch(self, query, *values)
        rows.append(len(found))

        return found

    async def rows_of_a_pass() -> int:
        rows.clear()
        monkeypatch.setattr(asyncpg.Connection, "fetch", counted)
        await copy.work()
        monkeypatch.undo()

        return sum(rows)

    counts: list[int] = []

    for swaps in (1, 3):
        for _ in range(swaps):
            await finished(stage, copy)

        await end_the_watch(stage, copy)
        await stage.finish(copy, passes=2 + 2 * swaps)
        counts.append(await rows_of_a_pass())

    assert collected(stage) == [WHOLE] * 4
    assert counts[0] == counts[1]


async def test_the_ledger_holds_the_last_transactions_of_the_payout_wallet_and_of_what_is_ready(stage: Stage, copy: Copy) -> None:
    for _ in range(2):
        await finished(stage, copy)

    await end_the_watch(stage, copy)
    await stage.finish(copy, passes=6)
    assert collected(stage) == [WHOLE] * 2

    async with stage.pooled_session() as connection:
        eth, sol = [await read_ledger(connection, asset, stage.clock(), DEPOSIT_LIMITS) for asset in ("ETH", "SOL")]

    assert (list(eth.last_txs), list(sol.last_txs)) == ([], [None])
