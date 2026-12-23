import argparse
import asyncio
import sys
from http import HTTPStatus

import httpx

DESCRIPTION = "Pays a deposit for a swap on a server that runs on in-memory networks."


async def fake_deposit(client: httpx.AsyncClient, swap: str, amount: str | None) -> str:
    answer = await client.get(f"/swaps/{swap.rstrip('/').rpartition('/')[2]}")

    if answer.status_code == HTTPStatus.NOT_FOUND:
        sys.exit("There is no such swap. Check the link.")

    found = answer.raise_for_status().json()
    asset, address, paid = found["deposit_asset"], found["deposit_address"], amount or found["deposit_amount"]
    paying = await client.post("/memory/deposits", json={"asset": asset, "address": address, "amount": paid})

    if paying.status_code == HTTPStatus.NOT_FOUND:
        sys.exit("This server does not run on in-memory networks, so there is nothing to fake.")

    if paying.status_code == HTTPStatus.UNPROCESSABLE_ENTITY:
        sys.exit(f"{paid} {asset} cannot be deposited.")

    paying.raise_for_status()

    return f"{paid} {asset} is on its way to {address}."


async def main() -> None:
    parser = argparse.ArgumentParser(prog="npm run fake-deposit --", description=DESCRIPTION)
    parser.add_argument("swap", help="the link of the swap page, or the id at its end")
    parser.add_argument("amount", nargs="?", help="when it is left out, exactly what the page asks for is deposited")
    parser.add_argument("--server", default="http://localhost:8000")
    asked = parser.parse_args()

    async with httpx.AsyncClient(base_url=asked.server) as client:
        try:
            sys.stdout.write(f"{await fake_deposit(client, asked.swap, asked.amount)}\n")
        except httpx.TransportError:
            sys.exit(f"No server answers at {asked.server}.")


if __name__ == "__main__":
    asyncio.run(main())
