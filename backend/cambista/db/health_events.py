from typing import TYPE_CHECKING

from cambista.domain.health import Problem

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy


async def save_health_event(connection: PoolConnectionProxy, problem: Problem, at: datetime) -> None:
    await connection.execute(
        """
        INSERT INTO health_events (code, detail, last_seen) VALUES ($1, $2, $3)
        ON CONFLICT (code, detail) DO UPDATE SET last_seen = greatest(health_events.last_seen, excluded.last_seen)
        """,
        problem.code,
        problem.network,
        at,
    )


async def read_health_events(connection: PoolConnectionProxy, since: datetime) -> set[Problem]:
    records = await connection.fetch("SELECT code, detail FROM health_events WHERE last_seen >= $1", since)

    return {Problem(record["code"], record["detail"]) for record in records}
