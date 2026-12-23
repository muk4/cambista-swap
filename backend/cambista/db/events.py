import json
from typing import TYPE_CHECKING

from cambista.domain.events import Event, EventType

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from asyncpg import Connection
    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.events import NewEvent


async def add_event(connection: Connection | PoolConnectionProxy, swap_id: UUID, event: NewEvent, at: datetime) -> None:
    await connection.execute("SELECT 1 FROM swaps WHERE id = $1 FOR UPDATE", swap_id)
    await connection.execute(
        "INSERT INTO events (swap_id, type, data, created_at) VALUES ($1, $2, $3, $4)",
        swap_id,
        event.type,
        json.dumps(dict(event.data)),
        at,
    )


async def read_events(connection: Connection | PoolConnectionProxy, swap_id: UUID, after: int) -> list[Event]:
    records = await connection.fetch("SELECT id, type, data, created_at FROM events WHERE swap_id = $1 AND id > $2 ORDER BY id", swap_id, after)

    return [Event(record["id"], EventType(record["type"]), json.loads(record["data"]), record["created_at"]) for record in records]
