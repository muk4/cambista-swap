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

- Backend: Python 3.13, FastAPI, PostgreSQL
- Frontend: Angular 21, PrimeNG 21
- Networks: Ethereum Sepolia, Solana devnet, Bitcoin signet
- Hosting: Render (backend), Cloudflare Pages (frontend), Supabase (database)
