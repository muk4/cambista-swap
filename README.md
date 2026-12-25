# Cambista Swap

Public demo of crypto-to-crypto swaps between Bitcoin, Ethereum and Solana on test networks. Ethereum and Solana work now, Bitcoin comes in stage 2.

## Context

The project is a practical check of how long it takes to build an app from a frozen specification in one shot and what comes out of it. A secondary goal is to evaluate Python as a backend language in a complete project, with Angular on the frontend.

The process:

1. The [PRD](docs/spec/prd.md), [architecture](docs/spec/architecture.md) and [mockups](docs/spec/screens) come first, and the [user stories](docs/spec/user-stories.md) are derived from them.
2. A human reviews everything and the specification is frozen.
3. The user stories are turned into [tickets](https://github.com/muk4/cambista-swap/issues?q=is%3Aissue) automatically.
4. A single orchestrating session works through all the tickets and closes them.

## Technologies

- Backend: Python, FastAPI, PostgreSQL
- Frontend: Angular 21, PrimeNG 21
- Networks: Ethereum Sepolia, Solana devnet, later Bitcoin signet
- Hosting: Render (backend), Cloudflare Pages (frontend), Supabase (database)

## Running it locally

Needs Node 24, [uv](https://docs.astral.sh/uv/) and Docker. The networks are simulated in memory, so no keys and no coins are needed.

1. `npm ci`
2. `npm run local` starts the database, the server and the page at http://localhost:4200. It needs the ports 4200, 8000 and 5433 free. Stop it with Ctrl+C.
3. Create a swap on the page, copy its link and run `npm run fake-deposit -- <link>`. The page then goes through the whole swap in about a minute.

Any valid addresses will do, for example `So11111111111111111111111111111111111111112` for Solana and `0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed` for Ethereum. An amount after the link, as in `npm run fake-deposit -- <link> 0.5`, deposits that amount instead of the right one. More than 2% off, it is refunded, and at or below the simulated network fee (0.0001 ETH or 0.00001 SOL) the swap fails. The simulated networks forget everything when the server stops, while the swaps stay in the database. `docker compose down -v` removes the database.

## Tests

`npm run check` runs every gate with the networks simulated in memory. `npm run test:full` runs the scenarios with real transactions on local networks in Docker: Ethereum on [Anvil](https://getfoundry.sh/anvil/overview), Solana on [solana-test-validator](https://docs.anza.xyz/cli/examples/test-validator), Bitcoin on [Bitcoin Core](https://bitcoincore.org) in regtest mode. The first run builds a small image with the validator from its official release. Both need Docker, and the containers disappear with the tests.

One of these tests kills the running server again and again during swaps and then counts every transaction that left the wallets. Its kills follow a fixed seed, another one is given with `npm run test:full -- --restart-seed=7`.

## A stuck Ethereum transaction

When `GET /health` says `QUEUE_STUCK ETH`, the owner replaces the transaction with the same payment and a higher fee. On a computer with the seed copy, put `ALCHEMY_API_KEY`, `PAYOUT_SEED` and `DEPOSIT_SEED` in `.env`, which git ignores, and run `npm run unstick -- <transaction hash>`. When the network has forgotten the hash, give the content of `payment_txs.raw_tx` instead. A stuck refund or collection of funds also needs `--deposit-index` with the `deposit_index` of its swap, and a stuck example deposit needs `--deposit-index 0`, the index of the test wallet. A refund keeps its amount, so its deposit address usually needs a little ETH for the higher fee. A collection needs none: it sends less by as much as the fee goes up, so anything else on the address stays there, and the script refuses when the fee goes up by the whole amount or more. The script shows the hash of the new transaction before it sends it. When the answer gets lost, check both hashes in the explorer before paying in any other way. The script saves nothing to the database.

For `QUEUE_STUCK BTC` run `npm run unstick -- --asset BTC <transaction hash>`, which needs only the seed that the transaction was sent from. The new transaction spends the same coins, so only one of the two can go through. A payout keeps its amount and takes the higher fee from its change. A refund or a collection, with `--deposit-index`, sends less by as much as the fee goes up. When the new fee would be over the ceiling of 50 satoshi for a virtual byte, the script says how high it is and who pays it, and sends nothing. Run it again with `--above-fee-ceiling` only when it has to be so high, because every further replacement costs more. The code shows only 3 hours after the transaction was sent, and until then the next payouts wait.
