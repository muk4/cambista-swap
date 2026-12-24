import argparse
import asyncio
import os
import sys

from cambista.chains.base import ProviderUnavailableError, RejectedError, WrongNetworkError
from cambista.main import ethereum_replacement

DESCRIPTION = (
    "Replaces a stuck Ethereum transaction with the same payment and a higher fee. "
    "A collection of funds pays the higher fee out of what it sends. It saves nothing to the database."
)


async def main() -> None:
    parser = argparse.ArgumentParser(prog="npm run unstick --", description=DESCRIPTION)
    parser.add_argument("transaction", help="its hash, or its raw content from payment_txs.raw_tx when the network forgot the hash")
    parser.add_argument(
        "--deposit-index", type=int, help="for a stuck refund or collection: the deposit_index of its swap, for an example deposit: 0"
    )
    asked = parser.parse_args()

    try:
        async with ethereum_replacement(os.environ, asked.deposit_index) as ethereum:
            ready = await ethereum.prepare(asked.transaction)
            check = (
                f"Before you pay in any other way, check {ready.tx.tx_hash} and {ready.old_hash} in the explorer. "
                f"Only one transaction with nonce {ready.nonce} can go through."
            )
            sys.stdout.write(
                f"Sending {ready.tx.tx_hash}\n"
                f"It pays {ready.tx.amount.normalize():f} ETH from {ready.sender} to {ready.to_address} with nonce {ready.nonce}.\n"
                f"The most it can cost in fees goes up from {ready.old_fee:f} to {ready.new_fee:f} ETH.\n"
                f"{check}\n"
            )
            sys.stdout.flush()

            try:
                await ethereum.send(ready)
            except (ProviderUnavailableError, RejectedError) as error:
                sys.exit(f"It may have been sent, although the answer was: {error}\n{check}")

            sys.stdout.write("The network has it.\n")
    except (ProviderUnavailableError, RejectedError, WrongNetworkError, ValueError) as error:
        sys.exit(f"This run sent nothing: {error}")


if __name__ == "__main__":
    asyncio.run(main())
