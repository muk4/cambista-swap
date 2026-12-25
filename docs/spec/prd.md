# PRD: cambista-swap (demo)

Version 1.6 - 2026-12-23. English copy of the approved Polish original.

Cambista Swap is a public demo of crypto-to-crypto swaps between Bitcoin, Ethereum and Solana on test networks. A visitor makes a real swap in a few minutes, with no account and no real money. It is a demo, not a commercial service.

Related documents: [architecture](architecture.md), [user stories](user-stories.md).

## Goal and scope

The demo is for anyone who wants to see how a crypto swap works. It is built in two stages: ETH and SOL first, then BTC.

| Success criterion | Threshold |
|---|---|
| Pairs working without manual help | 2 of 2 after stage 1, 6 of 6 after stage 2 |
| Double payouts after a service restart | 0 |
| Creating a swap, for a person who has wallets ready | up to 3 minutes |
| Running cost | 0 PLN |

Out of scope: accounts, KYC, real funds, tokens, other networks, notifications, connecting a wallet with a button, database backups, high availability.

| Asset | Network | Confirmations for deposit, payout and refund | Usual time | Explorer |
|---|---|---|---|---|
| BTC | Bitcoin signet | 1 | 10-20 minutes | mempool.space/signet |
| ETH | Ethereum Sepolia | 6 | 1-2 minutes | sepolia.etherscan.io |
| SOL | Solana devnet | 1 (`finalized` level) | under a minute | explorer.solana.com (with `?cluster=devnet`) |

Explorer links: `/tx/{hash}` and `/address/{address}`.

## Swap flow

| Status | When | Instruction on the page |
|---|---|---|
| Waiting for deposit | Swap created | Send [amount] to the address below. In one transaction, within 2%. |
| Waiting for confirmations | A correct deposit is detected | Wait for deposit confirmations (0/1). Usually [time]. |
| Payout in progress | Deposit confirmed | Wait for payout confirmations (2/6). To address [short]. Usually [time]. |
| Completed | Payout confirmed | Done, check your wallet. [Amount] is at address [short]. |
| Expired | Deadline passed with no deposit | Time is up, do not send a deposit. A deposit that arrives by [time] will be refunded, minus the network fee. |
| Refund in progress | Wrong amount or deposit after the deadline | We are refunding your deposit. [Reason]. We send the refund after the deposit is confirmed, usually within [time]. |
| Refunded | Refund confirmed | We refunded your deposit. [Reason]. Refund: [amount], after the network fee. |
| Failed | No confirmations for 24 hours, a Bitcoin deposit address that cannot be read for 6 hours, failed payout or refund, deposit smaller than the fee | The swap failed, contact us. Your deposit is recorded, do not send another one. Further deposits to this address are not returned automatically. Contact us about them. |

Final statuses are Completed, Expired, Refunded and Failed. Only Expired can still change, to Refund in progress.

There are two refund reasons: "You sent X instead of Y" or "The deposit arrived after the deadline".

The counter (x/N) and the "confirmations" events are the same for every network. On Solana N is 1, and the confirmation is the `finalized` level.

## Requirements

### A. Form

| ID | Requirement |
|---|---|
| FR-01 | The user picks two different assets. The default is ETH to SOL, because it is the fastest pair. |
| FR-02 | The user picks a rate: floating (taken when the deposit is confirmed) or fixed (taken when the swap is created, the service carries the price risk). |
| FR-03 | The form shows the payout amount and refreshes it every minute. The swap takes the rate from the moment "Create swap" is clicked. With a floating rate the amount is marked "≈" until the rate is set. |
| FR-04 | The amount must be within the limit. The form shows the minimum and maximum in the deposit asset. The maximum takes into account the free funds in the payout wallet, and when it is lower than the minimum, the NO_LIQUIDITY message is shown right away. |
| FR-05 | The user enters a payout address and a refund address. The backend checks both for the right network and rejects Bitcoin mainnet addresses. |
| FR-06 | The user confirms that their wallet is on the indicated network: "My wallet is on the Ethereum Sepolia test network". A link to instructions is next to it. |
| FR-07 | The system creates a swap with a random GUID and its own deposit address, and reserves funds for the payout. Before that it checks Cloudflare Turnstile, also for the example swap; without a valid token it returns BOT_CHECK. |

### B. Swap page

| ID | Requirement |
|---|---|
| FR-08 | A swap lives at `/swap/{guid}`. Anyone who knows the link sees the whole swap. There is no list of swaps. |
| FR-09 | Every swap page has: the line "x BTC → y ETH", the steps, and the instruction for the user (the largest element). Once the payout is set, the line shows the actual amounts. The steps are Deposit, Confirmations, Payout, Done. For a refund: Deposit, Refund, Refunded. After expiry: Deposit, Expired. |
| FR-10 | While waiting for a deposit the page shows: the address with the network name, buttons to copy the address and the amount (with a dot, e.g. 0.002, because many wallets do not accept a comma), a QR code, the time left until expiry, a link to the address in the explorer, and the warning "Do not send real BTC, you will not get it back". The warning sits above the deposit instruction, and the amount in the instruction is larger and bolder than the rest of the sentence. |
| FR-11 | The QR code contains the address and the amount, and for Ethereum also the Sepolia chain ID (EIP-681, 11155111). |
| FR-12 | The page refreshes the status and events every 5 seconds, until the status is Completed, Refunded or Failed. |
| FR-13 | The console shows the full history of the swap with times, newest at the bottom. It is a plain grey log: time and description, no colors, links or transaction hashes. |
| FR-14 | Console events: swap created, waiting for deposit, deposit detected, confirmations, deposit confirmed, rate set, payout sent, payout failed and retrying, payout confirmed, swap completed, amount outside tolerance, deposit after the deadline, refund sent, refund confirmed, swap expired, error. |
| FR-15 | While the swap is in progress, and in the Failed status, there is a button that copies the link. In the other statuses there is "New swap" and a link to the payout or refund in the explorer. |
| FR-39 | The browser remembers the last started swap, meaning one created with the "Create swap" button, also when nothing was deposited. Just opening the new swap form does not clear it. The form page then has a "Return to your last swap" link. |

### C. Deposit

| ID | Requirement |
|---|---|
| FR-16 | A swap expires after the deadline, but only once a check of the address finds no deposit. A deposit detected before the status changes to Expired is on time, also after a break in the service. Time is measured by the server clock, not by block timestamps. |
| FR-17 | The first detected deposit decides the swap. An amount within tolerance gives "Waiting for confirmations", any other gives "Refund in progress". |
| FR-18 | When an unconfirmed deposit disappears from the network, the status does not change. The next deposit to that address takes its place, and the amount is checked again. |
| FR-19 | A deposit without the required confirmations 24 hours after detection ends the swap with the Failed status. So does a Bitcoin deposit address that nobody can read for 6 hours, once the time to deposit has passed. |
| FR-20 | Tokens and deposits from contracts are ignored and are not returned. |

### D. Payout

| ID | Requirement |
|---|---|
| FR-21 | Rates are kept in a database table that is refreshed every 60 seconds. The form and swaps take the rate from this table. When refreshing fails, the last rate stays, and the user sees it on the page. |
| FR-22 | After the deposit is confirmed the system sends the payout on its own, calculated from the amount actually received. The service pays the payout network fee and calculates it before every transaction, because for example an ETH payout to a new address costs much more gas. |
| FR-23 | One payment is one signed transaction. It is saved to the database before sending, and the system resends it every few seconds, also after a restart, until it is confirmed. It never signs a second one. The network fee is 2-3 times higher than the market fee. |
| FR-24 | Before signing, the system checks that the transfer will go through. When it will not (e.g. no funds), it tries again after 1, 10 and 60 minutes, then the swap gets the Failed status. After signing, the swap gets the Failed status when the network rejects the transaction or executes it with an error, when the transaction expires, or when it is not confirmed within an hour, on Bitcoin within 3 hours. |

### E. Refunds and errors

| ID | Requirement |
|---|---|
| FR-25 | The system watches the address for the whole swap and for 6 more hours after the Completed, Expired or Refunded status, or until the limit of further deposits is reached (FR-26). A deposit after expiry gives "Refund in progress". |
| FR-26 | The first 10 further deposits of a swap go back to the refund address and never change the status. Every one counts, whatever its amount and whatever happens to it. Later ones stay on the address: the address is no longer watched, one console line says that further deposits are not returned automatically any more and to contact us, and the page says it below the status from then on, with the "Contact us" link. When a further deposit is smaller than the fee, or its refund fails, it stays on the address. After the Failed status it stays there too, unless its refund was already sent (FR-29). |
| FR-27 | A refund is sent after the deposit is confirmed, from the deposit address, minus the network fee. After that it works as in FR-23 and FR-24. |
| FR-28 | A first deposit smaller than the refund fee is not returned. The swap ends with the Failed status and the text "The deposit is smaller than the refund fee, we cannot send it back". |
| FR-29 | In the Failed status the system sends nothing more, also not for further deposits: the page says that they are not returned automatically and that the user should contact us about them. The "Contact us" link in the error box (address from the `CONTACT_EMAIL` environment variable) opens an email with a link to the swap. The owner handles the rest manually, after checking in the explorer that the sent transaction did not go through. |

### F. Test network and pages

| ID | Requirement |
|---|---|
| FR-30 | Every page has a grey bar "Test network: coins have no value", with the word "Test" in bold. |
| FR-31 | Next to the form there is "Get test coins". The user enters an address, and the faucet sends coins and shows a link to the transaction. Cloudflare Turnstile protects it against bots. All claims together get at most 100 USD of each coin within 24 hours, and after that the faucet answers FAUCET_EMPTY. The form starts with an amount of about 8 USD, so that the faucet coins are enough for a swap and the network fee. |
| FR-32 | "How it works" explains the swap and how to set up the test network in a wallet for each asset. "About" briefly describes the demo and links to the code on GitHub. Both pages are static, except for the wallet balances (FR-41). |
| FR-33 | The interface and events are in Polish and English. At the start the browser picks the language: a Polish browser shows Polish, every other one shows English. The switch is in the header. Amounts on the page always use a dot, e.g. 0.002. |
| FR-40 | The "Show me an example" button fills in the form: ETH to SOL, about 2 USD and the addresses of the service test wallets. Only the rate type can be changed, and "Enter your own details" goes back to the normal form. After "Create swap" is clicked the service sends the deposit itself from the ETH test wallet, so the user needs no wallet and deposits nothing. From then on it is a normal swap with real transactions, and the payout goes to the SOL test wallet. The deposit screen is the same as in a normal swap, with the message "We are making the deposit for you, you do not need to do anything" at the top. The ending is the same as in a normal swap (E-18). |
| FR-41 | At the bottom of the "About" page are the service wallets, including the ETH test wallet. Each shows the balance, the value in USD, the state OK or Low, the address with a copy button and a link to the explorer, and a payout wallet also shows the free funds. Low means the balance is below the alert threshold. The rest of the page does not wait for the balances: until the server responds it shows "Checking balances...", and on error "Could not check balances". |

### G. Running the service

| ID | Requirement |
|---|---|
| FR-34 | After a swap is completed and its address was watched for 6 more hours (FR-25), the whole balance of the address goes to the payout wallet, as long as it is larger than the fee. A deposit that waits for confirmation or refund is not taken, and an address where a refund failed is skipped. |
| FR-35 | `GET /health` checks the database, the balance of every payout wallet and the balance of the ETH test wallet. It returns "OK", or for example "LOW: BTC" when a balance is below the threshold, and code 503 when the database is down. It also returns "DEGRADED: [codes]" when in the last hour any error code from the error table occurred, a swap got the Failed status, there was an unhandled exception (API or background loops), some background loop stopped working, or rates have not been refreshed for an hour. After an hour with no new events it returns "OK" again. Exception: the code `QUEUE_STUCK` with the network stays as long as the transaction of a failed payment is waiting to get into a block and blocks the queue. The owner then replaces it with the `unstick` script. UptimeRobot asks every 5 minutes and emails the owner when the word "OK" is missing. These requests also keep Render and Supabase from going to sleep. |
| FR-36 | Completed swaps stay in the database with no time limit. The system never deletes them. |
| FR-37 | The application does not start when the network provider (mempool.space, Alchemy) does not point to a test network. |
| FR-38 | When a network provider is down, a swap with that network cannot be created, and swaps in progress wait. The outage time does not count towards the limits from FR-19 and FR-24. It does count towards the 2 hours for a deposit, but a deposit made during the outage is on time (FR-16). The form shows the PROVIDER_DOWN message right away. |

## Rules and limits

The values are in configuration, not in code.

| Rule | Value |
|---|---|
| Service fee | floating rate 3%, fixed rate 4% |
| Payout amount | deposit × price of deposit asset / price of payout asset × (1 - fee), rounded down |
| Swap amount | from 2 to 50 USD at the current rate, but no more than the free funds (90% of the balance minus reservations) and the daily payout limit |
| Deposit tolerance | ±2% |
| Time to deposit | 2 hours |
| Watching the address after a final status | 6 hours |
| Further deposits returned automatically | the first 10 of a swap (FR-26) |
| Rate refresh | every 60 seconds (FR-21) |
| Active swaps (no final status) | 20 per deposit network |
| Fund reservation | sum of payouts of active swaps up to 90% of the wallet balance, released in a final status, for a refund already when its deposit is confirmed, and for a failed payout only when its transaction can no longer go through |
| Daily payout limit | 500 USD per asset, checked when the swap is created (NO_LIQUIDITY) |
| Faucet | worth 10 USD, once a day per IP address and wallet address, and at most 100 USD of each coin a day in total for everyone. A day is 24 hours from a claim. Over the total it returns FAUCET_EMPTY. It pays from the unreserved funds of the payout wallet, which the owner tops up manually. |
| Example swap | about 2 USD, up to 50 a day in total for everyone. The owner tops up and empties the test wallets, ETH and SOL, manually. When ETH runs out, the example returns EXAMPLE_LIMIT. |
| Wallet alert threshold | worth 100 USD, separately for each coin and for the ETH test wallet |
| Balances on the page | checked at most once a minute, no matter how many visitors there are |
| Requests | 120 per minute per IP address |

## API and messages

| Endpoint | Role |
|---|---|
| `GET /quote` | quote and limits for a pair |
| `POST /swaps` | create a swap |
| `GET /swaps/example` | what the example swap will exchange, for its form |
| `POST /swaps/example` | example swap |
| `GET /swaps/{guid}` | swap state |
| `GET /swaps/{guid}/events?after={id}` | new events |
| `GET /faucet` | how much of each coin the faucet gives |
| `POST /faucet` | test coins |
| `GET /wallets` | balances and addresses of the service wallets and test wallets |
| `GET /health` | state of the database, wallets and errors from the last hour, for UptimeRobot |

| Error code | HTTP | Message |
|---|---|---|
| VALIDATION | 422 | next to the field, e.g. "Incomplete or invalid Ethereum address" |
| SWAP_LIMIT | 503 | Too many swaps at once. Try again in a moment. |
| NO_LIQUIDITY | 503 | We do not have enough [asset]. You can swap at most [amount] right now. When not even the minimum can be swapped: We are out of [asset] for now. Choose another pair. |
| PROVIDER_DOWN | 503 | The [name] network is temporarily down. Choose another pair. |
| RATE_LIMITED | 429 | Too many attempts. Try again in a minute. |
| EXAMPLE_LIMIT | 429 | Today's examples are used up. Try again tomorrow. |
| FAUCET_LIMIT | 429 | Test coins can be claimed once a day. |
| FAUCET_EMPTY | 503 | The faucet is empty. Try again tomorrow. |
| BOT_CHECK | 403 | We could not check that you are not a bot. Refresh the page. |
| NOT_FOUND | 404 | There is no such swap. Check the link. |
| no response | - | The server is starting, this can take up to a minute. |

## Technical solution

| Area | Decision |
|---|---|
| Look | as in the "Screens" section |
| Code | public repository on GitHub, without keys or passwords |
| Tests | one set of scenarios (every status, refund and retry), run in two modes. Fast: in-memory networks, on every code change. Full: real transactions on local networks (Bitcoin regtest, Anvil, solana-test-validator), on demand and before every deployment. In both modes the test controls the clock. |
| Frontend | Angular 21 and PrimeNG 21 (the last version under the free MIT license) on Cloudflare Pages, on the default pages.dev domain |
| Statistics | Cloudflare Web Analytics, no cookies |
| Backend | Python and FastAPI on the free Render plan, Frankfurt region, as the only service in the workspace (750 hour limit). One process: API, deposit detection and payouts. So that two copies do not send money at the same time during a deployment, on Render the loops start 3 minutes after startup. |
| Database | Postgres on Supabase Free (500 MB), through the pooler in session mode, with the public API turned off. The whole state is in the database, so a restart loses nothing. Amounts are NUMERIC and Decimal, never float. |
| Networks | Network name, provider and explorer are in configuration. A new network is added through the common adapter interface, without changes to the swap logic. The required number of confirmations is in configuration; a network with immediate finality has 1. |
| Bitcoin | mempool.space and bdkpython. WebSocket, with a read every 60-120 seconds as a fallback. |
| Ethereum and Solana | Alchemy. ETH: web3.py, reading consecutive blocks. SOL: solders and solana-py, deposits from the address transaction history, a balance change is only a signal. |
| Prices | Kraken public API in USD, no key, three coins in one request |
| Keys | test keys only, in environment variables. Deposit addresses and test wallets come from a separate seed, and its copy is kept outside the server. |
| Payouts | one queue per network, so that transactions do not block each other |
| Abuse | CORS only for the frontend. The IP address comes from the Render proxy, not from a client header. |
| Privacy | We collect only IP addresses for limits and the emails someone sends us. |

## Risks

| Risk | What we do about it |
|---|---|
| Someone sends real funds, because ETH and SOL addresses look the same on mainnet | Warnings (FR-06, FR-10, FR-30). We do not detect or return such deposits. |
| Render puts the free service to sleep, restarts or suspends it | The state comes back from the database. If problems repeat, a paid plan for 7 USD a month. |
| A test network gets reset or shut down | Networks are in configuration. |
| A browser flags a crypto page as a scam | Test network bar, link to the code, we never ask for wallet keys. |
| mempool.space does not publish its limits and may block us | WebSocket and infrequent polling. Before stage 2, a test with 80 addresses at once. |
| Alchemy gives 30 million compute units (CU) a month | Polling no more often than every 5 seconds uses about 20 million (Alchemy rates) |
| Test BTC is hard to get | Amount limit, small faucet and recovering deposits (FR-34) |

## Screens

User stories refer to these numbers. Amounts and addresses in the pictures are examples. The pictures show the Polish version of the interface. There is no E-10.

### Form

E-01. New swap

<img src="screens/E-01.png" width="440" alt="E-01. New swap">

E-02. Field errors

<img src="screens/E-02.png" width="440" alt="E-02. Field errors">

E-03. Phone, with the "Return to your last swap" link

<img src="screens/E-03.png" width="240" alt="E-03. Phone, with the return link">

E-04. Server message, one place for all of them

<img src="screens/E-04.png" width="440" alt="E-04. Server message">

E-05. Default pair, server starting

<img src="screens/E-05.png" width="440" alt="E-05. Default pair, server starting">

### Test coins

E-06. Coin and address

<img src="screens/E-06.png" width="440" alt="E-06. Coin and address">

E-07. Sent

<img src="screens/E-07.png" width="440" alt="E-07. Sent">

E-08. Limit reached

<img src="screens/E-08.png" width="440" alt="E-08. Limit reached">

### Example swap

E-28. Form with example data

<img src="screens/E-28.png" width="440" alt="E-28. Form with example data">

E-09. The service makes the deposit

<img src="screens/E-09.png" width="440" alt="E-09. The service makes the deposit">

### Swap page

E-11. Waiting for deposit

<img src="screens/E-11.png" width="440" alt="E-11. Waiting for deposit">

E-12. Waiting for deposit, last 10 minutes

<img src="screens/E-12.png" width="440" alt="E-12. Last 10 minutes">

E-13. Waiting for deposit, phone

<img src="screens/E-13.png" width="240" alt="E-13. Waiting for deposit, phone">

E-14. Waiting for an ETH deposit

<img src="screens/E-14.png" width="440" alt="E-14. Waiting for an ETH deposit">

E-15. Waiting for confirmations

<img src="screens/E-15.png" width="440" alt="E-15. Waiting for confirmations">

E-16. Payout in progress

<img src="screens/E-16.png" width="440" alt="E-16. Payout in progress">

E-17. SOL payout in progress

<img src="screens/E-17.png" width="440" alt="E-17. SOL payout in progress">

E-18. Completed

<img src="screens/E-18.png" width="440" alt="E-18. Completed">

### When something goes wrong

E-19. Expired

<img src="screens/E-19.png" width="440" alt="E-19. Expired">

E-20. Refund in progress

<img src="screens/E-20.png" width="440" alt="E-20. Refund in progress">

E-21. Refunded

<img src="screens/E-21.png" width="440" alt="E-21. Refunded">

E-22. Failed

<img src="screens/E-22.png" width="440" alt="E-22. Failed">

E-23. Bad link

<img src="screens/E-23.png" width="440" alt="E-23. Bad link">

### Information pages

E-24. How it works

<img src="screens/E-24.png" width="440" alt="E-24. How it works">

E-25. How it works, phone

<img src="screens/E-25.png" width="240" alt="E-25. How it works, phone">

E-26. About, with the service wallets

<img src="screens/E-26.png" width="440" alt="E-26. About, with the service wallets">

E-27. About, phone

<img src="screens/E-27.png" width="240" alt="E-27. About, phone">
