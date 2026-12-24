from dataclasses import replace
from typing import TYPE_CHECKING

from deposit_steps import finished
from vanishing_deposits import detected

from cambista.config import DEPOSIT_LIMITS, Config

if TYPE_CHECKING:
    from decimal import Decimal

    from interfering_network import InterferingNetwork
    from stage import Copy, Stage

    from cambista.chains.base import ChainAdapter

HOUR = 3600

WATCH = 6 * 3600
MARGIN = 300
AFTER_THE_WATCH = WATCH + MARGIN + 1
DAY = 86400
WHILE_LOST = DAY + 2 * HOUR
RARELY_ASKED = Config(database_url="", deposit_limits=replace(DEPOSIT_LIMITS, counted_silence_seconds=DAY))
COLLECTIONS = "SELECT status FROM payments WHERE kind = 'sweep' ORDER BY id"


def collected(stage: Stage, asset: str = "ETH") -> list[Decimal]:
    network = stage.networks[asset]

    return list(network.received(network.payout_address()).values())


async def end_the_watch(stage: Stage, copy: Copy) -> None:
    await copy.find_deposits()
    stage.clock.advance(AFTER_THE_WATCH)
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


def signed_collections(stage: Stage, eth: InterferingNetwork) -> int:
    return eth.receivers.count(stage.networks["ETH"].payout_address())


async def lose_a_further_deposit(stage: Stage, copy: Copy, amount: str = "0.3") -> tuple[dict[str, str], str]:
    swap = await finished(stage, copy)
    lost = await detected(stage, copy, swap, amount)
    stage.networks["ETH"].forget(lost)

    return swap, lost


def bring_back(stage: Stage, lost: str) -> None:
    stage.networks["ETH"].bring_back(lost)
    stage.networks["ETH"].mine(6)
    stage.clock.advance(HOUR)


async def wait_until_given_up(stage: Stage, network: ChainAdapter | None = None) -> None:
    async with stage.copy(RARELY_ASKED, ETH=network or stage.networks["ETH"]) as copy:
        for _ in range(WHILE_LOST // HOUR):
            stage.clock.advance(HOUR)
            await copy.find_deposits()

            if await stage.column(COLLECTIONS):
                return


async def refuse_the_collection(stage: Stage, copy: Copy) -> None:
    network = stage.networks["ETH"]
    network.refused_addresses.add(network.payout_address())
    await copy.pay_out("ETH")
    network.refused_addresses.clear()


async def collection_sent_beside_a_lost_deposit(stage: Stage, copy: Copy) -> tuple[dict[str, str], str, str]:
    swap, lost = await lose_a_further_deposit(stage, copy)
    await wait_until_given_up(stage)
    await copy.pay_out("ETH")
    [*_, tx_hash] = await stage.tx_hashes()

    return swap, lost, str(tx_hash)
