from typing import TYPE_CHECKING

from cambista.db.events import add_event
from cambista.db.swaps import save_progress

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.flow import Step


async def save_step(connection: PoolConnectionProxy, step: Step, at: datetime) -> None:
    await save_progress(connection, step.swap)

    for event in step.events:
        await add_event(connection, step.swap.id, event, at)
