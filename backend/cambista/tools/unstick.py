import argparse
import asyncio
import os
import sys
from typing import TYPE_CHECKING, Protocol

from cambista.chains.base import ProviderUnavailableError, RejectedError, WrongNetworkError
from cambista.main import bitcoin_replacement, ethereum_replacement

if TYPE_CHECKING:
    from decimal import Decimal

    from cambista.chains.base import SignedTx

DESCRIPTION = (
    "Replaces a stuck transaction with the same payment and a higher fee. "
    "A collection of funds pays the higher fee out of what it sends, and so does a refund in BTC. It saves nothing to the database."
)


class Ready(Protocol):
    @property
    def tx(self) -> SignedTx: ...

    @property
    def old_hash(self) -> str: ...

    @property
    def sender(self) -> str: ...

    @property
    def to_address(self) -> str: ...

    @property
    def tied_by(self) -> str: ...

    @property
    def old_fee(self) -> Decimal: ...

    @property
    def new_fee(self) -> Decimal: ...


class Replacing[ReadyTx: Ready](Protocol):
    async def prepare(self, transaction: str) -> ReadyTx: ...

    async def send(self, replacement: ReadyTx, /) -> None: ...


async def replace[ReadyTx: Ready](network: Replacing[ReadyTx], asset: str, transaction: str) -> None:
    ready = await network.prepare(transaction)
    check = (
        f"Before you pay in any other way, check {ready.tx.tx_hash} and {ready.old_hash} in the explorer. "
        f"Only one transaction {ready.tied_by} can go through."
    )
    sys.stdout.write(
        f"Sending {ready.tx.tx_hash}\n"
        f"It pays {ready.tx.amount.normalize():f} {asset} from {ready.sender} to {ready.to_address} {ready.tied_by}.\n"
        f"The most it can cost in fees goes up from {ready.old_fee:f} to {ready.new_fee:f} {asset}.\n"
        f"{check}\n"
    )
    sys.stdout.flush()

    try:
        await network.send(ready)
    except (ProviderUnavailableError, RejectedError) as error:
        sys.exit(f"It may have been sent, although the answer was: {error}\n{check}")

    sys.stdout.write("The network has it.\n")


async def main() -> None:
    parser = argparse.ArgumentParser(prog="npm run unstick --", description=DESCRIPTION)
    parser.add_argument("transaction", help="its hash, or its raw content from payment_txs.raw_tx when the network forgot the hash")
    parser.add_argument(
        "--deposit-index", type=int, help="for a stuck refund or collection: the deposit_index of its swap, for an example deposit: 0"
    )
    parser.add_argument("--asset", choices=("ETH", "BTC"), default="ETH", help="the coin of the transaction, ETH unless given")
    parser.add_argument("--above-fee-ceiling", action="store_true", help="only for BTC: lets the new fee go over highest_fee_rate")
    asked = parser.parse_args()

    if asked.above_fee_ceiling and asked.asset != "BTC":
        parser.error("--above-fee-ceiling is only for BTC")

    try:
        if asked.asset == "BTC":
            async with bitcoin_replacement(os.environ, asked.deposit_index, may_pass_ceiling=asked.above_fee_ceiling) as bitcoin:
                await replace(bitcoin, asked.asset, asked.transaction)
        else:
            async with ethereum_replacement(os.environ, asked.deposit_index) as ethereum:
                await replace(ethereum, asked.asset, asked.transaction)
    except (ProviderUnavailableError, RejectedError, WrongNetworkError, ValueError) as error:
        sys.exit(f"This run sent nothing: {error}")


if __name__ == "__main__":
    asyncio.run(main())
