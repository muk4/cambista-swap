from typing import TYPE_CHECKING

from cambista.db.events import add_event
from cambista.db.health_events import save_health_event
from cambista.db.swaps import read_swap_status, save_progress
from cambista.domain.health import HealthCode, Problem
from cambista.domain.swap import SwapStatus

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.flow import Step


async def save_step(connection: PoolConnectionProxy, step: Step, at: datetime) -> None:
    if step.swap.status is SwapStatus.FAILED and await read_swap_status(connection, step.swap.id) != SwapStatus.FAILED:
        await save_health_event(connection, Problem(HealthCode.SWAP_FAILED), at)

    await save_progress(connection, step.swap)

    for event in step.events:
        await add_event(connection, step.swap.id, event, at)
