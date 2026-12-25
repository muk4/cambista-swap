from dataclasses import replace
from typing import TYPE_CHECKING

from cambista.config import DEPOSIT_LIMITS, Config

if TYPE_CHECKING:
    from stage import Copy, Stage

DAY = 86400
GONE = 60
FIRST = ["swap_created", "waiting_for_deposit ETH", "deposit_detected 0.01 ETH", "confirmations 0 deposit 6"]
PAYMENTS = "SELECT kind || ' ' || status FROM payments ORDER BY id"
RARELY_ASKED = Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, counted_silence_seconds=DAY))


async def detected(stage: Stage, copy: Copy, swap: dict[str, str], amount: str | None = None) -> str:
    tx_hash = stage.deposit(swap, amount)
    await copy.find_deposits()

    return tx_hash


async def wait_until_gone(stage: Stage, copy: Copy) -> None:
    await copy.find_deposits()
    stage.clock.advance(GONE)


async def vanished(stage: Stage, copy: Copy, swap: dict[str, str], amount: str | None = None) -> str:
    tx_hash = await detected(stage, copy, swap, amount)
    stage.networks["ETH"].forget(tx_hash)

    return tx_hash


async def lost(stage: Stage, copy: Copy, swap: dict[str, str], amount: str | None = None) -> str:
    tx_hash = await vanished(stage, copy, swap, amount)
    await wait_until_gone(stage, copy)

    return tx_hash


async def lose_the_first_and_pay_again(stage: Stage, copy: Copy) -> tuple[dict[str, str], str]:
    swap = await stage.create()
    old = await lost(stage, copy, swap)
    stage.deposit(swap)

    return swap, old


async def assert_paid_out_and_nothing_returned(stage: Stage, swap: dict[str, str]) -> None:
    assert (await stage.status(swap), stage.paid_out(swap), stage.refunded(swap)) == ("completed", ["0.194"], [])
