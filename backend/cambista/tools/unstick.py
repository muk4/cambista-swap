import argparse
import asyncio
import os
import sys

from cambista.chains.base import ProviderUnavailableError, RejectedError, WrongNetworkError
from cambista.main import replace_stuck_ethereum

DESCRIPTION = "Replaces a stuck Ethereum transaction with the same payment and a higher fee. It saves nothing to the database."


async def main() -> None:
    parser = argparse.ArgumentParser(prog="npm run unstick --", description=DESCRIPTION)
    parser.add_argument("transaction", help="its hash, or its raw content from payment_txs.raw_tx when the network forgot the hash")
    parser.add_argument("--deposit-index", type=int, help="only for a stuck refund: the deposit_index of its swap")
    asked = parser.parse_args()

    try:
        sent = await replace_stuck_ethereum(os.environ, asked.transaction, asked.deposit_index)
    except (ProviderUnavailableError, RejectedError, WrongNetworkError, ValueError) as error:
        sys.exit(f"Nothing was sent: {error}")

    sys.stdout.write(
        f"Sent {sent.tx.tx_hash}\n"
        f"It pays {sent.tx.amount.normalize():f} ETH from {sent.sender} to {sent.to_address} with nonce {sent.nonce}.\n"
        f"The most it can cost in fees went up from {sent.old_fee:f} to {sent.new_fee:f} ETH.\n"
    )


if __name__ == "__main__":
    asyncio.run(main())
