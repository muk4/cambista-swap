from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from database_session import session
from failing_payments import OTHER_ETH, TO_OTHER_ETH

if TYPE_CHECKING:
    from interfering_network import InterferingNetwork
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

KINDS_OF_A_NEWER_VERSION = ["kind_of_a_newer_version"]


async def save_as_a_newer_version(stage: Stage, kind: str, status: str, tx_state: str | None = None) -> None:
    async with session(stage.database_url) as newer_version:
        payment_id = await newer_version.fetchval(
            """
            INSERT INTO payments (kind, asset, to_address, amount, status, next_attempt_at)
            VALUES ($1, 'ETH', 'somebody', 0.001, $2, $3) RETURNING id
            """,
            kind,
            status,
            stage.clock(),
        )

        if tx_state is not None:
            await newer_version.execute(
                """
                INSERT INTO payment_txs (payment_id, tx_hash, raw_tx, chain_data, amount, state, confirmations)
                VALUES ($1, 'newer', '', '{}', 0.001, $2, 0)
                """,
                payment_id,
                tx_state,
            )


@pytest.mark.parametrize("kind", KINDS_OF_A_NEWER_VERSION)
@pytest.mark.parametrize("status", ["queued", "retry_wait"])
async def test_a_waiting_payment_of_an_unknown_kind_is_left_alone_and_stops_nobody(
    stage: Stage, copy: Copy, eth: InterferingNetwork, kind: str, status: str
) -> None:
    await save_as_a_newer_version(stage, kind, status)
    await stage.queue_payout(copy, **TO_OTHER_ETH)
    await stage.finish(copy)

    assert eth.receivers == [OTHER_ETH]
    assert await stage.column("SELECT status FROM payments ORDER BY id") == [status, "confirmed"]


@pytest.mark.parametrize("kind", KINDS_OF_A_NEWER_VERSION)
@pytest.mark.parametrize("saved", [("sent", "unknown"), ("sent", "pending"), ("failed", "unknown"), ("failed", "pending")], ids="-".join)
async def test_nothing_is_signed_beside_an_open_transaction_of_an_unknown_kind(
    stage: Stage, copy: Copy, eth: InterferingNetwork, kind: str, saved: tuple[str, str]
) -> None:
    await save_as_a_newer_version(stage, kind, *saved)
    await stage.queue_payout(copy, **TO_OTHER_ETH)

    with pytest.raises(ValueError, match=kind):
        await copy.pay_out("ETH")

    assert (eth.receivers, stage.networks["ETH"].received(OTHER_ETH)) == ([], {})


@pytest.mark.parametrize("tx_state", ["dead", "reverted"])
async def test_a_failed_payment_of_an_unknown_kind_that_can_never_go_through_stops_nobody(stage: Stage, copy: Copy, tx_state: str) -> None:
    await save_as_a_newer_version(stage, KINDS_OF_A_NEWER_VERSION[0], "failed", tx_state)
    swap = await stage.queue_payout(copy, **TO_OTHER_ETH)
    await stage.finish(copy)

    assert await stage.status(swap) == "completed"
    assert sum(stage.networks["ETH"].received(OTHER_ETH).values()) > Decimal(0)
