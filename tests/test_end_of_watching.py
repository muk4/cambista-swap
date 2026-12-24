from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from collecting import AFTER_THE_WATCH, COLLECTIONS, MARGIN, WATCH, collected
from deposit_steps import finished

from cambista.config import ETHEREUM, SOLANA, Config

if TYPE_CHECKING:
    from stage import Copy, Stage

pytestmark = pytest.mark.anyio

OLDEST_CURRENT_READ = max(ETHEREUM.newest_block_seconds, SOLANA.newest_slot_seconds)


def test_the_margin_comes_from_the_configuration_and_is_longer_than_a_current_node_may_lag() -> None:
    margin = Config(database_url="").deposit_limits.watch_margin_seconds

    assert margin == MARGIN
    assert margin > OLDEST_CURRENT_READ


@pytest.mark.parametrize("end", ["completed", "refunded"])
@pytest.mark.parametrize("early", [0, 90])
async def test_a_deposit_that_a_lagging_node_hides_at_the_end_of_watching_goes_back(stage: Stage, copy: Copy, end: str, early: float) -> None:
    network = stage.networks["ETH"]
    swap = await finished(stage, copy, end)
    returned = stage.refunded(swap)
    await copy.find_deposits()
    stage.clock.advance(WATCH - early)
    network.fall_behind()
    stage.deposit(swap, "0.3")
    network.mine(6)
    stage.clock.advance(OLDEST_CURRENT_READ)
    await copy.work()
    assert await stage.column(COLLECTIONS) == []

    network.catch_up()
    await stage.finish(copy)
    assert (stage.refunded(swap), collected(stage)) == ([*returned, "0.2999"], [])

    stage.clock.advance(AFTER_THE_WATCH)
    await stage.finish(copy)
    assert collected(stage) == ([Decimal("0.0099")] if end == "completed" else [])


async def test_a_deposit_within_the_margin_goes_back_too(stage: Stage, copy: Copy) -> None:
    swap = await finished(stage, copy)
    await copy.find_deposits()
    stage.clock.advance(WATCH + MARGIN)
    await copy.find_deposits()
    stage.deposit(swap, "0.3")
    stage.clock.advance(1)
    await stage.finish(copy, passes=6)

    assert (stage.refunded(swap), collected(stage)) == (["0.2999"], [Decimal("0.0099")])
