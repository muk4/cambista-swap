from typing import TYPE_CHECKING

from deposit_steps import finished

if TYPE_CHECKING:
    from decimal import Decimal

    from stage import Copy, Stage

WATCH = 6 * 3600
DAY = 86400
COLLECTIONS = "SELECT status FROM payments WHERE kind = 'sweep' ORDER BY id"


def collected(stage: Stage, asset: str = "ETH") -> list[Decimal]:
    network = stage.networks[asset]

    return list(network.received(network.payout_address()).values())


async def end_the_watch(stage: Stage, copy: Copy) -> None:
    await copy.find_deposits()
    stage.clock.advance(WATCH + 1)
    await copy.find_deposits()


async def watched_to_the_end(stage: Stage, copy: Copy) -> dict[str, str]:
    swap = await finished(stage, copy)
    await end_the_watch(stage, copy)

    return swap


async def collection_sent(stage: Stage, copy: Copy) -> tuple[dict[str, str], str]:
    swap = await watched_to_the_end(stage, copy)
    await copy.pay_out("ETH")
    [*_, tx_hash] = await stage.tx_hashes()

    return swap, str(tx_hash)
