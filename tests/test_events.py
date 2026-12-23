import asyncio
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import asyncpg
import pytest
from database_session import session
from swapping import create, swapping

from cambista.db.events import add_event
from cambista.domain.events import EventType, NewEvent

if TYPE_CHECKING:
    from httpx import AsyncClient

pytestmark = pytest.mark.anyio

AT = datetime(2026, 12, 23, 12, 6, tzinfo=UTC)
BLOCKED_SECONDS = 0.5


async def types_after(client: AsyncClient, swap_id: str, after: int) -> list[tuple[int, str]]:
    events = (await client.get(f"/swaps/{swap_id}/events", params={"after": after})).json()

    return [(event["id"], event["type"]) for event in events]


async def save(database_url: str, swap_id: str, event_type: EventType) -> None:
    async with session(database_url) as writer, writer.transaction():
        await add_event(writer, uuid.UUID(swap_id), NewEvent(event_type), AT)


async def test_two_events_saved_at_the_same_time_are_both_seen_by_a_browser_that_polls(database_url: str) -> None:
    async with swapping(database_url) as client:
        swap_id = (await create(client)).json()["id"]
        last_seen = (await types_after(client, swap_id, 0))[-1][0]

        async with session(database_url) as first:
            transaction = first.transaction()
            await transaction.start()
            await add_event(first, uuid.UUID(swap_id), NewEvent(EventType.DEPOSIT_DETECTED), AT)
            second = asyncio.create_task(save(database_url, swap_id, EventType.CONFIRMATIONS))
            await asyncio.wait({second}, timeout=BLOCKED_SECONDS)
            seen_meanwhile = await types_after(client, swap_id, last_seen)

            if seen_meanwhile:
                last_seen = seen_meanwhile[-1][0]

            await transaction.commit()
            await second

        seen_later = await types_after(client, swap_id, last_seen)

    assert [event_type for _, event_type in [*seen_meanwhile, *seen_later]] == ["deposit_detected", "confirmations"]


async def test_an_event_waits_for_whoever_holds_the_swap(database_url: str) -> None:
    async with swapping(database_url) as client:
        swap_id = (await create(client)).json()["id"]

        async with session(database_url) as holder:
            async with holder.transaction():
                await holder.execute("SELECT 1 FROM swaps WHERE id = $1 FOR NO KEY UPDATE", uuid.UUID(swap_id))
                writer = asyncio.create_task(save(database_url, swap_id, EventType.CONFIRMATIONS))
                done, _ = await asyncio.wait({writer}, timeout=BLOCKED_SECONDS)

                assert not done

            await writer


async def test_an_event_cannot_be_saved_for_a_swap_that_does_not_exist(database_url: str) -> None:
    async with swapping(database_url):
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await save(database_url, str(uuid.uuid4()), EventType.ERROR)


def test_the_events_are_the_ones_from_the_requirements_in_their_order() -> None:
    assert [event.value for event in EventType] == [
        "swap_created",
        "waiting_for_deposit",
        "deposit_detected",
        "confirmations",
        "deposit_confirmed",
        "rate_set",
        "payout_sent",
        "payout_retrying",
        "payout_confirmed",
        "swap_completed",
        "amount_outside_tolerance",
        "late_deposit",
        "refund_sent",
        "refund_confirmed",
        "swap_expired",
        "error",
    ]
