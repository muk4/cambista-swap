from typing import TYPE_CHECKING

import pytest
from failing_payments import HOUR, MINUTE
from interfering_network import InterferingNetwork
from swapping import BTC_TO_ETH, ETH_TO_BTC, SOL_TO_ETH

from cambista.chains.base import TxKind
from cambista.config import PAYMENT_LIMITS, Config
from cambista.db.payments import read_recent_payouts

if TYPE_CHECKING:
    from stage import Stage

pytestmark = pytest.mark.anyio


async def test_a_payout_is_told_about_the_recent_ones_from_the_wallet_and_a_refund_is_not(stage: Stage) -> None:
    eth = InterferingNetwork(stage.networks["ETH"])

    async with stage.copy(ETH=eth) as copy:
        for _ in range(3):
            await stage.queue_payout(copy, **SOL_TO_ETH)
            await stage.finish(copy)

        await stage.queue_refund(copy)
        await stage.finish(copy)

        async with stage.pooled_session() as connection:
            recent = await read_recent_payouts(connection, "ETH", 2)
            await connection.execute("UPDATE payment_txs SET state = $1 WHERE id = 2", TxKind.DEAD)
            alive = await read_recent_payouts(connection, "ETH", 5)

    told = [transfer.recent for transfer in eth.transfers]
    assert [len(payouts) for payouts in told] == [0, 1, 2, 0]
    assert (len(recent), len(alive)) == (2, 2)
    assert recent[0] == alive[0]


@pytest.mark.parametrize(("form", "asset", "hours"), [(ETH_TO_BTC, "BTC", 3), (BTC_TO_ETH, "ETH", 1)])
async def test_a_payout_without_a_block_is_given_up_after_a_time_that_fits_the_network(
    stage: Stage, form: dict[str, str], asset: str, hours: int
) -> None:
    async with stage.copy() as copy:
        swap = await stage.queue_payout(copy, **form)

        await copy.pay_out(asset)

        for _ in range(hours * HOUR // MINUTE):
            await copy.pay_out(asset)
            assert await stage.status(swap) == "paying_out"
            stage.clock.advance(MINUTE)

        await copy.pay_out(asset)
        assert await stage.status(swap) == "failed"


def test_only_bitcoin_waits_longer_for_a_block() -> None:
    config = Config(database_url="")

    assert [config.payment_limits_of(asset) == PAYMENT_LIMITS for asset in ("ETH", "SOL", "BTC")] == [True, True, False]
