# Cambista Swap

Public demo of crypto-to-crypto swaps between Bitcoin, Ethereum and Solana on test networks.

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
- Networks: Ethereum Sepolia, Solana devnet, Bitcoin signet
- Hosting: Render (backend), Cloudflare Pages (frontend), Supabase (database)

## Running it locally

Needs Node 24, [uv](https://docs.astral.sh/uv/) and Docker. The networks are simulated in memory, so no keys and no coins are needed.

1. `npm ci`
2. `npm run local` starts the database, the server and the page at http://localhost:4200. Stop it with Ctrl+C.
3. Create a swap on the page, copy its link and run `npm run fake-deposit -- <link>`. The page then goes through the whole swap in about a minute.

Any valid addresses will do, for example `So11111111111111111111111111111111111111112` for Solana and `0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed` for Ethereum. An amount after the link, as in `npm run fake-deposit -- <link> 0.5`, deposits that amount instead of the right one. More than 2% off, it is refunded, and at or below the simulated network fee (0.0001 ETH or 0.00001 SOL) the swap fails. The simulated networks forget everything when the server stops, while the swaps stay in the database. `docker compose down` removes the database.
