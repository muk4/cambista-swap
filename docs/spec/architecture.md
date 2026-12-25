# Architecture: cambista-swap

Version 1.5 - 2026-12-23. English copy of the approved Polish original.

How the system is built. What it has to do is described in the [PRD](prd.md). This version matches PRD 1.6. The layout of the document is a shortened arc42.

## 1. Context and parts of the system

![Context and parts of the system](diagrams/system-overview.svg)

The backend checks the Turnstile token before the faucet sends anything and before a swap is created. `is_bot_check_on` in `backend/cambista/config.py` switches this off, on the server and, through `npm run api:types`, on the page; it is off during development and the launch (US-24) turns it on. Only the backend has the wallet keys, in environment variables. The user's wallet does not connect to the service: the user sends the deposit to the given address on their own. The backend reads the contact address for the "Contact us" link from the `CONTACT_EMAIL` variable and passes it to the frontend through the API, so it is neither in the code nor in the repository.

## 2. Decisions

| Decision | Why |
|---|---|
| One process: API and background work together | Fits the free Render plan and needs no queue between services |
| The whole state in Postgres, no Redis | A restart loses nothing, and a status change, a payout and an event are saved together or not at all |
| A separate deposit address for every swap | It is clear right away whose deposit it is, with no accounts and no transfer notes |
| Every network behind the same interface | BTC arrives in stage 2 with no changes to the swap logic |
| One payment at a time leaves an address | No need to manage transaction numbering (nonce), and the demo has little traffic |
| An event is a type and data, with no ready text | The frontend builds the text, so it works in Polish and English |
| Time, networks and prices are passed in from outside | A test plugs in its own and does not wait two hours for a swap to expire |

## 3. Code

### Repository layout

```text
backend/cambista/
  domain/      statuses, transitions, amounts, fees, limits
  services/    operations: create a swap, accept a deposit, pay out, refund
  chains/      base.py (network interface) + eth, sol, btc, memory
  prices/      prices from Kraken + a version for tests
  bot_check/   base.py + Turnstile, no check while it is off, a version for tests
  db/          tables, queries, migrations
  workers/     background loops
  api/         endpoints, error codes, rate limit
  config.py    all values from the PRD and network names
  main.py      puts everything together and starts it
  tools/       owner scripts (unstick)
frontend/      Angular: pages, components, API client, texts in PL and EN
tests/         scenarios in two modes
docs/spec/     PRD, this document, user stories, test scenarios
backend/pyproject.toml, uv.lock   dependencies
.github/workflows/   CI
render.yaml    deployment configuration
.env.example   variable names, without values
AGENTS.md      project layout and rules for the AI
REVIEW.md      review rules for every pull request
```

Quality is guarded by Biome (frontend) and by Ruff, Pyright and import-linter (backend). Import-linter checks the rules from the next section. Besides the scenarios there are `domain` tests, one shared set of adapter tests for every network, and a real Postgres wherever locks matter. We also test a lagging node and a restart between saving a transaction and sending it. On the local networks one test also kills the server process during swaps, at moments that a seed chooses, and then checks on the chain that every payment left exactly once.

### Who may use what

- `domain` imports nothing from the rest of the project. It is pure functions, so its tests take seconds.
- `services` uses `domain`, `db`, `prices`, the network interface and the bot check interface. The names ETH, SOL and BTC do not appear there in any condition. The network interface is in `chains/base.py`, the price interface in `prices/base.py` and the bot check interface in `bot_check/base.py`. Import-linter forbids `services` from importing specific networks, price sources and bot checks.
- `api` and `workers` only call `services`. They do not change statuses themselves.
- Only `main.py` knows which networks are turned on. Ethereum and Solana are on when `ALCHEMY_API_KEY`, `PAYOUT_SEED` and `DEPOSIT_SEED` are all set, and with only some of them the application does not start. Bitcoin needs the same two seeds and one more thing: `IS_BITCOIN_ON` in `backend/cambista/config.py`. While it is off, BTC is neither in the form nor accepted by the API, has no loops, sends no request, is not in `/health` or among the service wallets, the faucet does not give it and How it works does not name it. The page learns it through `npm run api:types`, like `is_bot_check_on`. Switch it off again only when no swap with BTC and no faucet claim of BTC is open, because nobody would follow it.

### Network interface

```python
class ChainAdapter(Protocol):
    async def check_testnet(self) -> None: ...         # stops the startup when it is not a testnet
    def is_valid_address(self, address: str) -> bool: ...
    def deposit_address(self, index: int) -> str: ...  # from the deposit seed, 0 = test wallet
    def payout_address(self) -> str: ...               # payout wallet
    async def balance(self, address: str) -> Decimal: ...

    async def find_deposits(self, addresses, cursor) -> Reading: ...  # addresses also tell our payments from them
    async def deposit_state(self, deposit: Deposit) -> TxState: ...

    async def transfer_fee(self, transfer: Transfer) -> Decimal: ...  # asks for the fee, signs nothing
    async def sign(self, transfer: Transfer) -> SignedTx: ...
    async def broadcast(self, tx: SignedTx) -> None: ...
    async def tx_state(self, tx: SignedTx) -> TxState: ...

Deposit(address, tx_hash, amount)
Reading(deposits, cursor, is_complete, is_current, failures, age_seconds, unread)  # is_current False = the node stands still, None = it was not asked
                                        # failures = what broke for one address while the others were read
                                        # age_seconds = how long before this read its oldest answer was asked for, 0 on ETH and SOL
                                        # unread = addresses the provider answers nothing usable about while it answers about others, with the seconds since the last try,
                                        #          is_complete and age_seconds leave them out, always empty on ETH and SOL
Transfer(from_index, to_address, amount, after, deposit, recent)  # from_index None = payout wallet, after = chain_data of the last transaction from it
                                                          # deposit = hash of the deposit a refund or a collection gives back, only BTC needs it
                                                                  # recent = chain_data of the last 20 payouts that are not dead, newest first, only for a payout
SignedTx(tx_hash, raw_tx, chain_data, amount)
TxState(kind, confirmations)

# TxState.kind:
#   unknown    the network does not know it, but it may still go through
#   pending    the network knows it, confirmations are missing (0 = not in a block yet)
#   confirmed  has as many confirmations as the network configuration requires
#   reverted   is in a block, but executed with an error
#   dead       will certainly never go through
```

- `balance` counts only transactions with all the required confirmations, so it changes at the same moment as `tx_state` becomes `confirmed`. The shared adapter tests check this.
- `find_deposits` returns only transfers executed without an error, because a failed transfer is also in a block. On Ethereum the receipts tell this. A block with more than 3 transfers to our addresses gets all its receipts in one request, because anybody can send hundreds of tiny transfers in one block, and one request for each would go over the free rate and stop the reading at that block.
- A read may stop before the newest block. `deposits` holds every deposit up to `cursor`, both are always saved, and the next read goes on from there. `is_complete` is true only when the read reached the newest block the network had when the read started. Only then does `read_through` move, do overdue swaps close and can a watch end. A read that leaves a gap raises instead. The newest block, or on Solana the newest slot, must also be recent, at most 2 minutes old, because a node that stands still would otherwise look like one that has read everything. A read of such a node has `is_current` false and counts as no answer (see "Deadlines and outages"). While old blocks are still being caught up on, `is_current` stays true. One small gap stays on Ethereum: when the newest block is replaced by another one at the same height, the read notices it only with the next block.
- Anybody can send many tiny transfers to a Solana deposit address, so every address has its own limit of time and requests in a read, all of them share one limit, and those that waited longest go first. Every step is saved in `watch_cursor`, also in the middle of a slot. A part of the history with the same balance at both ends holds no deposit and is skipped, so a deposit is found with a few requests among thousands of transactions. Parts of up to 5 transactions, and every part with a payment of ours, are read one by one, because a refund and a new deposit of the same amount leave the balance as it was. After 11 changes smaller than 0.001 SOL, our own payments not counted, an address is searched only for changes of at least 0.001 SOL: smaller deposits stay there, and a swap that has no other deposit expires. The log tells it. That is as many as the deposits of a swap that count, so only small transfers made by programs, which are no deposits, can make a counted deposit be overlooked. After 20 deposits an address is not read any more either. A swap never gets that far, because its address is no longer watched after the main deposit and 10 further ones, and an address that is not watched is no longer in `watch_cursor`. A test keeps the two numbers from falling below what counts. An address that is still being read makes the whole read incomplete, so no swap of that network expires until its history is read to the end.
- With no address to watch, the Solana adapter asks only once a minute whether the provider works (`idle_seconds`), and on every read once it does not. Otherwise nobody would notice an outage before the first swap.
- The Solana adapter takes our payments from the deposit addresses out of `payment_txs`, every time after it has read the balances. A transaction is saved there before it is sent, so a payment that is in a balance is always in the list, also after a restart and with two copies. `watch_cursor` holds the payments that the search has passed. While another one may still come, its address costs one more request in a read, and a `dead` one is not in the list. Money that the owner sends back by hand is not in the table, so a deposit of the same amount right after it can be missed.
- The Bitcoin provider allows about one request in 1.5 seconds, so up to 80 addresses are read in turn, at most 2 in a pass (`reads_at_once`), and each one again after 2 minutes (`reread_seconds`). A websocket (`track-addresses`) only tells which address to read sooner: its messages can be lost, and only a read decides about money. One round of 80 addresses takes over 3 minutes, so a read is complete once every address has an answer, apart from those that cannot be read (see below), and `age_seconds` says how old the oldest one is. `read_through` and every deadline use that moment instead of the start of the read. So after an outage or a restart every address is read before any swap is closed. `watch_cursor` holds only the number of the read in this copy: deposits are told again until a read comes with the cursor that was saved with them.
- A Bitcoin address that cannot be read holds back no other one. The history of an address can be longer than the provider gives or than we take: an answer over 4 MB (`most_answer_bytes`) is cut off and thrown away. When the provider refuses one address, answers too much about it, or keeps failing at it while it answers about others, for at least 90 seconds, the address goes to `unread` and is asked about every 2 minutes. Only an answer about another address proves that the fault is in this one, an answer about the newest block does not. So after every failure that no answer about an address followed, the next pass first asks about a random address that nobody was ever shown (`unused_address`). While failures go on it does so only in every other pass, because the passes between read the real addresses also when the provider is slow or does not answer about the random one. It also settles the case of a single watched address: a stranger who makes it unreadable cannot make Bitcoin look down, and a provider that answers about no address at all does not look like one bad address. The other swaps are closed as usual, each by a read of its own address, and what happens to the swap of the unread one is in "Deadlines and outages".
- An answer of the Bitcoin provider that does not have the expected shape, such as a page of a proxy, a hash that is not 64 hexadecimal characters or a spent output without the spending transaction, is no answer and decides nothing. Only a valid hash of another first block means a wrong network.
- A refusal (429, 5xx) or a lost connection of the Bitcoin provider stops all requests for 5 seconds, then twice as long each time, up to 2 minutes. Only when no address is read for 90 seconds after a failure (`patience_seconds`) does a read fail and the outage begin, also when the provider still tells the newest block. An outage forgets which addresses could not be read, so each has to fail again after it. The newest block is asked for once a minute, and the first block of the chain is checked again with every new one. Blocks on signet can be an hour apart, so a node counts as standing still only when its newest block is over 3 hours old or lower than one already seen. A height that nobody has confirmed for 3 hours is forgotten, so one absurd answer does not stop Bitcoin until a restart.
- A Bitcoin deposit is a transaction and an address: its outputs to that address are added up, and one transaction to the addresses of two swaps is two deposits.
- `sign` asks the network whether the transfer will go through, and calculates the fee itself. For a refund and for collecting funds it subtracts the fee from the amount, for a payout it does not. It sets the fee 2-3 times higher than the market fee. For Ethereum the gas comes from the network, because a transfer to a new address takes more of it. The whole fee is charged, so a refund to an existing address leaves nothing on the deposit address. For a new address the network gives up to 1.5% more gas than needed, and the fee for the rest stays there. When the estimate, or the simulation on Solana, fails in an unknown way or gets no answer, the same transfer is tried to our own payout address, and once more to the receiver. When only the receiver fails, it is `RejectedError`, otherwise `ProviderUnavailableError`, so no address can make a payment wait for ever and a short outage costs no attempt. An answer that only means "try later" is `ProviderUnavailableError` at once, whoever the receiver is: too many requests (429 or -32005, as an HTTP status or in the answer), a status of 500 or more, a lost connection, a node that is behind, and the texts with which the provider asks to try again. A receiver that only makes the check too slow still counts as failing. On Ethereum the gas is asked for at the block of the balance, and a node from before the last deposit or transaction that was seen confirmed signs nothing, so an old balance refuses no payment.
- A Solana account holds either nothing or at least a minimum that `sign` asks the network for. So a refund also takes along a remainder that could not stay, an address that would drop below the minimum after paying the fee sends nothing back (`AmountBelowFeeError`), and a payout below the minimum to a new address is `RejectedError`. A refund counts what the address holds at the `confirmed` level, about a second old, but money that arrives between signing and execution leaves a remainder that could not stay, so the network refuses the refund, it ends as `dead` and the owner sends the money back by hand.
- On Bitcoin a payout spends only confirmed coins, the largest first, and the rest goes back to the payout wallet. It never spends a coin that one of the last 20 payouts (`recent_payouts`) already spends, unless that one is `dead`. When the free coins are too few and the provider still shows such a coin, or one that waits for a block, the payout waits instead of failing. A refund spends exactly the outputs of its own deposit, and a collection those of the main deposit first. When such a deposit has lost its block, the payment waits; when it is gone or spent, it is `RejectedError`. Every transaction can be replaced (RBF). The fee is 2.5 times the fastest one, from 2 to 50 satoshi for a virtual byte. An output below the dust limit is refused before anything is signed.
- `broadcast` only sends. Only `tx_state` tells whether a transaction went through. When the network already has the transaction, waiting or in a block, `broadcast` returns normally, and the shared adapter tests check this. An answer that can also mean that it already went through, such as "already known", "nonce too low" or "already processed", is not a refusal either. The adapter counts confirmations in its own way: ETH and BTC in blocks, Solana gives 0, and 1 once the level is `finalized`. The rest of the system and the frontend see only x of N.
- Errors: `ProviderUnavailableError` (the provider does not respond), `RejectedError` (only a real refusal: no funds, or the network does not accept the transaction), `AmountBelowFeeError`.

| Difference | Ethereum | Solana | Bitcoin (stage 2) |
|---|---|---|---|
| Finding deposits | consecutive blocks, stepping back 6 blocks when the hash of the last read block no longer matches | the address transaction history since the last known slot; a balance change is only a signal, so an address with money is also read while a payment from it is on its way and once an hour, and a read counts only when the history explains the balance; a long history is searched by the balance after its transactions; several transfers in one transaction are added up, transfers made by programs do not count | reading addresses in turn, with a websocket that tells which one to read first |
| When `dead` | another transaction with 6 confirmations used its nonce; `reverted` also only after 6 | its blockhash expired at the `finalized` level and it is neither in the full history nor among the transactions of its sender; we check with a margin of blocks, and a read error is never `dead` | another, confirmed transaction spent its funds |

### Tables

| Table | What it holds | Key columns |
|---|---|---|
| `swaps` | one swap | `id` (GUID), pair, rate type, `status`, `reason`, amounts, rate, addresses, `deposit_index`, `reserved_amount`, `is_example`, `expires_at`, `watch_until`, `is_deposit_limit_reached`, `unread_since`, `unread_at` |
| `deposits` | every detected deposit up to the limit of a swap | `swap_id`, `tx_hash`, `amount`, `is_main`, `state`, `detected_at`, `confirm_deadline`, `answered_at`, `gone_since` |
| `payments` | the intent to send money | `kind`, `swap_id`, `deposit_id`, `asset`, `to_address`, `amount`, `status`, `attempts`, `next_attempt_at`, `confirm_deadline` |
| `payment_txs` | every signed transaction | `payment_id`, `tx_hash`, `raw_tx`, `chain_data`, `amount`, `state`, `answered_at`, `refusals` |
| `collections` | the collection of funds of a swap | `swap_id`, `payment_id` (empty when there was nothing to take), `tries`, `tried_at` |
| `events` | console entries | `id` (increasing), `swap_id`, `type`, `data`, `created_at` |
| `faucet_claims` | who took coins and when | `ip`, `address`, `asset`, `payment_id`, `created_at` |
| `chain_state` | state of each network | `asset`, `watch_cursor`, `read_through`, `silent_since`, `down_since` |

The database itself guarantees that at most one payout or refund comes out of one deposit, that a payment has at most one transaction, that a swap has at most one payout and one row in `collections`, which points to its only collection that may still go through, and that the pair `swap_id` and `tx_hash` in `deposits` does not repeat.

The `prices` table holds the last rate of every asset (`asset`, `price_usd`, `updated_at`). A migration inserts initial values, so there is always a rate, and swaps and the form take it only from there.

For `GET /health`, the `health_events` table holds the time of the last event (`code`, `detail`, `last_seen`), one row per code and network (see "Health and alerts"). A restart does not clear it, two copies share it, and the response has only codes and networks, without details.

### Health and alerts

`GET /health` answers 503 with `DOWN` only when the database does not answer, because Render takes any other status than 2xx for a broken version. Everything else is 200: `OK`, or `LOW: ETH, ETH test`, `DEGRADED: ...`, or both joined with `; `. No other answer may contain "OK", because UptimeRobot looks for that word.

- **Low.** A payout wallet or the ETH test wallet (`test_wallets`) is worth less than `low_balance_usd`. The page uses the same rule. Health asks no network for a balance before it has passed its check. Health asks a network for a balance at most every 5 minutes (`health_balance_max_age_seconds`), and takes a newer one when the page or the form has read it.
- **Degraded for an hour** after the last event of its kind:

| Code | When |
|---|---|
| every code from the API error table | it was answered to anybody, also to a stranger who asked for it on purpose |
| `SWAP_FAILED` | a swap got the Failed status, saved in the same database transaction |
| `UNHANDLED_ERROR` | an exception nothing expected, in a request or a background loop. A provider that does not answer and a database that asks to try again are no such exceptions |
| `PROVIDER_DOWN` | also when a network is down (`chain_state.down_since`, see "Deadlines and outages"), or a payment has got no answer from the provider for 10 minutes (`unanswered_seconds`), or a deposit address cannot be read for 10 minutes (`unread_alarm_seconds`) |
| `LOOP_STOPPED` | a loop crashed, or for 5 minutes past its interval has not ended a pass, or every pass failed for a reason other than a silent provider (`loop_silence_seconds`). A loop that waits for its network to pass the check is not watched |
| `RATES_STALE` | a rate is older than an hour |
| `BALANCE_UNKNOWN` | a balance could not be read for 15 minutes (`unreadable_balance_seconds`) |

- `QUEUE_STUCK` is not saved: it is there exactly as long as the transaction is stuck.
- The same event is saved at most every 10 seconds (`health_event_resolution_seconds`), so a flood of refused requests costs no writes. A copy also remembers its events, so one that could not be saved is still told. All events that are saved together have one limit of 1 second (`health_save_seconds`), so `/health` answers well within the 5 seconds that Render waits, also when nothing can be saved.
- The page reads balances at most once a minute, and `/health` at most every 5 minutes. A read costs about 70 Alchemy compute units for all three wallets (`eth_blockNumber` and `eth_getBalance` for each of the two on Ethereum, `getBalance` on Solana), so about 0.6 million a month from health alone and at most 3 million with visitors all the time.

### Names

The same names are used in the database, in the API and in the frontend. The frontend takes its types from OpenAPI.

| Field | Values |
|---|---|
| `swaps.status` (order as in the PRD) | `waiting_deposit`, `confirming`, `paying_out`, `completed`, `expired`, `refunding`, `refunded`, `failed` |
| `swaps.reason` | `wrong_amount`, `late_deposit`, `below_fee`, `no_confirmations`, `payment_failed` |
| `payments.kind` | `payout`, `refund`, `faucet`, `example_deposit`, `sweep` |
| `payments.status` | `queued`, `sent`, `retry_wait`, `confirmed`, `failed` |
| `events.type` | one list in `domain`, in the order from FR-14 |
| `deposits.state`, `payment_txs.state` | values of `TxState.kind` |

### Background loops

| Loop | How often | What it does |
|---|---|---|
| Deposits, separate for every network | every 5 seconds | finds deposits, counts confirmations, and at the end checks deadlines and the collection of funds |
| Payments, separate for every network | every 5 seconds | signs, sends, checks and retries |
| Prices | every 60 seconds | fetches prices from Kraken and saves them in the `prices` table |

The whole backend is async. We call blocking libraries in a separate thread, so that they do not stop the API. Every loop catches errors, has timeouts on network calls and records that it is alive; `GET /health` shows a loop that has stopped. A loop that crashed starts again. The database has `lock_timeout` and `statement_timeout`, and `idle_in_transaction_session_timeout` releases the locks of a copy that vanished in the middle of a transaction after 15 seconds.

## 4. Swap flow

![Swap statuses and transitions between them](diagrams/swap-status-flow.svg)

Final statuses: Completed, Expired, Refunded, Failed.

### Status change

- All transitions are in `domain`. Any other transition raises an exception.
- A status change and every event start with locking the swap row (`SELECT ... FOR UPDATE`) and checking the status again. A payment is created in the same database transaction. `services` opens the database transaction; functions from `db` get a connection and do not commit on their own. While a lock is held there are no network calls: we ask the network before the lock, and after it we check the status once more. We always take locks in this order: `chain_state`, swap, payment.
- A new deposit takes the place of the main one (`is_main`) only when the network returns `dead` for the main one, or has returned `unknown` in every answer about it for at least a minute (`gone_seconds`). A swap that has already expired still goes to a refund.
- The new main deposit is one found after the lost one, that the network knows at that moment and that has no payment yet. Its amount is checked again, its confirmations start from 0 and its 24 hours run from the moment it was detected. A lost deposit that comes back is a further deposit and is refunded. Only when its replacement is gone too, and it is confirmed itself, does it take the place again, so two nodes that disagree cannot swap the places back and forth.
- One `unknown` can come from a node that is behind, so the minute starts when the first such answer is saved (`gone_since`) and ends only with an answer in a read that started after it. Any other answer starts it again, also one that another copy got. Until it ends, nothing is decided: no place is handed over, no further deposit is refunded and the 24 hours do not fail the swap.
- While the network does not answer about the main deposit, nothing happens to the further ones, because one of them may have to take its place.
- A deposit found after the 2 hours takes the place of a lost one like any other: the swap never expired, so the deposit is on time (FR-16), also at a fixed rate.

### Creating a swap

A swap, the faucet and the example swap first lock the asset row in `chain_state`, calculate the free funds and only then save themselves. This way two requests at once will not spend the same money.

Free funds are 90% of the balance minus the reservations, minus the payouts completed in the last 10 minutes and minus open faucet payments.

- **Reservation.** Every swap that can still be paid out reserves its payout, so the reservation follows from the status and ends in every final one, with one exception: a failed payout whose signed transaction can still go through (`unknown` or `pending`) keeps it until that transaction is `dead` or `reverted`. If it goes through after all, it counts like a completed payout, with the margin below. It also counts towards the daily limit in both cases. A swap in `refunding` keeps it only until its main deposit is confirmed, because until then a new deposit can take the place of a lost one and the swap can still go back to `confirming`. The reservation is `reserved_amount`, and the actual payout amount once the rate is set. `reserved_amount` is not cleared at the end.
- **Margin of 10 minutes.** The node that gives the balance may be behind the one that confirmed the payout, and then the money already paid out still looks free. So a payout counts as missing from the balance only when it was completed, or seen as confirmed after it had failed, more than 10 minutes before we asked for the balance. Until then it may be subtracted twice: for a few minutes there is too little free money, never too much.
- **Refund after expiry.** A late deposit is always refunded and never leads to a payout. A refund leaves from the deposit address and takes nothing from the payout wallet, so it does not need a reservation.

An open faucet payment is one that is queued, sent or waiting for a retry, or one that failed while its transaction can still go through. A confirmed one gets the same margin of 10 minutes as a payout. The faucet neither counts towards the daily payout limit nor is it held back by it.

`GET /wallets` shows free funds from the same formula, but locks nothing, and answers `PROVIDER_DOWN` when a balance has never been read. We keep the balances for the page in memory for a minute, so the number of visitors does not increase the number of requests to network providers. A decision about a new swap always asks for the balance again, and the page gets that balance too. The form uses the same memory: when the provider fails or is slow, it gets the last known balance and does not wait for the provider longer than a second.

The test wallet is the first address (index 0) from the deposit seed, separate for ETH and SOL. Swaps get indexes from 1, so deposit finding and fund collection do not touch it. An example swap is a normal swap, and its deposit is an `example_deposit` payment from the ETH test wallet. It is created together with the swap, as long as the test wallet balance minus open example deposits is enough for the amount and the fee.

### Example swap

`POST /swaps/example` takes the rate type and a Turnstile token, nothing else. The pair, the value in USD and the number a day are in the configuration: ETH to SOL, 2 USD, 50. The amount is the smallest one worth 2 USD at the rate in `prices`, the payout goes to the SOL test wallet and a refund to the ETH test wallet. `GET /swaps/example` gives the same values to the form without asking about the test wallet. The checks go in this order, and the first refusal wins: a network of the pair is down (`PROVIDER_DOWN`), the bot check, the number of the day, the test wallet balance and the fee (`EXAMPLE_LIMIT`), then what every swap checks (`SWAP_LIMIT`, `NO_LIQUIDITY`). No request to a network provider is made before the bot check and the number of the day have passed.

- **50 a day.** A day is a UTC calendar day, as for the daily payout limit. Every saved example counts, also one whose deposit failed later. The count, the swap and the `example_deposit` payment are read and saved under the lock of the asset rows, in one database transaction, so two requests, two copies and a crash cannot pass the limit or leave a swap without its deposit.
- **Room in the test wallet.** An open example deposit is one that is queued or waiting for a retry while its swap still waits for a deposit, one that is sent, one that failed while its transaction can still go through, or one confirmed within the margin of 10 minutes. Each one takes its amount and a fee at the price of the new one off the balance.
- **The deposit** is sent only while the swap waits for a deposit, so never to an expired swap and never after somebody else paid it. It leaves from the test wallet with the fee on top, and everything in "Sending money" holds for that address on its own. A pass of the payment loop tries at most one example deposit, so refused ones do not delay a payout. One that gets no answer from `sign` while `check_testnet` answers uses up an attempt, like a faucet claim or a collection, so it does not keep the next example from its turn; an outage, when the check does not answer either, uses up none. When it can never arrive (no transaction could be signed, or the network returned `reverted` or `dead`) the swap fails with `payment_failed`. When its transaction may still go through, the swap goes on waiting: a deposit that arrives within the 2 hours is a normal one, and a later one goes back to the test wallet.
- **A stranger** who sends coins to the address of an example is treated as in any swap: a wrong amount goes back to the refund address, which is the test wallet, and the right amount is exchanged to the SOL test wallet. Dust smaller than the refund fee that is found before our own deposit takes its place as the main one, so the swap ends as `failed` with `below_fee` and our 2 USD stay on the address, from where only the owner can take them with the seed; this is accepted, because it costs at most 2 USD for each of the 50 examples a day.
- **It counts** in the 50 examples, the active swaps of the deposit network, the reservations and the daily payout limit of the payout asset, and in the requests per IP address. There is no other limit of swaps per IP address.
- **Cost.** An example asks for the balance and for the fee, and then costs what a deposit, a payout and a collection cost: about 1,500 compute units for the deposit, 500 for the payout on Solana and 1,500 for the collection, about 4,000 in all. 50 a day are about 6 million a month.

### Faucet

`GET /faucet` says how much of each coin a claim gives: 10 USD at the rate in `prices`, without asking a network. `POST /faucet` takes a coin, an address and a Turnstile token, checks them in this order and stops at the first refusal: the network is down (`PROVIDER_DOWN`), the address is wrong, the bot check, the limit of the person (`FAUCET_LIMIT`), the daily total of the coin, the balance, the free funds (the last three answer `FAUCET_EMPTY`). No request to a network provider is made before the bot check and both limits have passed. The claim and its `faucet` payment are saved in one database transaction, under the lock of the asset row, and from then on the payment goes the way of every other payment (see "Sending money"). The request then waits for the signed transaction until 8 seconds have passed since it came (`answer_wait_seconds`), so that a copy told to stop, which gives open requests 10 seconds, still sends the answer, and answers with its hash, or without it, and then the page links to the address (scenario 26). It waits for nothing once the payment waits for a retry.

- **Once a day** for an IP address and for a wallet address, each on its own and for all coins together: the day is the 24 hours from the claim. `faucet_claims` allows one row per IP and one per address, which holds with two requests, two copies and a crash. An Ethereum address and a Bitcoin address that starts with `tb1` are saved in lower case, so another spelling is the same address. An IPv6 address counts as its /64 network.
- **Daily total** of 100 USD of each coin for everyone together, so that somebody with many IP addresses cannot empty the payout wallet. Every row in `faucet_claims` of the coin counts as 10 USD, whatever the rate does later, and whether its payment fails or not. The rows live for those 24 hours, so there is nothing else to keep. The check before the balance read only saves the request: the one under the lock of the asset row decides, so two claims or two copies cannot both take the last place. A version from before the total does not check it, so claims that it answers during a deployment or after a rollback can go over.
- **On Bitcoin** a claim leaves the payout wallet like a payout, and nothing else leaves it until the claim is in a block (see "Sending money"). A payout or refund of a main deposit that is ready is signed first, but one that turns up while a claim is on its way waits for that block, on signet about 10 minutes. The daily total allows at most 10 claims of BTC to do that. While the wallet is taken, a claim answers without a hash and the page links to the address.
- **Only a saved claim counts.** A refused one, whatever the reason, uses up nothing. A saved one counts also when its payment fails later: the address may refuse transfers on purpose, and a transaction that was given up may still go through.
- **The IP address** is kept only in `faucet_claims` and only for that day. A loop deletes older rows every 10 minutes (`forget_seconds`), and so does every claim before it looks at the limit. It is not logged by the faucet.
- **Cost.** A claim asks for the balance once and then costs what one payout costs: about 1,500 compute units on Ethereum and 500 on Solana, mostly for asking about the transaction until it is confirmed. A refusal for the bot check, the limit or the daily total costs nothing, one for an empty faucet costs the balance read. 10 million compute units a month, what polling leaves over, are more than 200 claims a day, or about 80 when the examples use up their limit every day.

### Sending money

A payout, a refund, the faucet, an example deposit and a collection of funds all go the same way:

1. The loop takes the oldest payment that is ready to send from `payments` and signs the transaction, unless the network is down. A payment waiting for `next_attempt_at` does not block others. Payouts and refunds of main deposits go before the refunds of further deposits, so a flood of one swap holds back nobody when the provider allows only a few requests, and all of them go before the faucet. A pass tries to sign at most one faucet payment, because claims for addresses that refuse transfers cost a request each and a payout that arrives meanwhile must not wait for all of them. A claim that gets no answer from `sign` while `check_testnet` answers uses up an attempt, so it does not keep the others from their turn. Collections of funds come last: they are also checked only after the payments of users were sent, and not at all while the network is down or stops answering. Within each group the oldest goes first.
2. It locks the payment row, checks that the payment has no transaction yet, saves it in `payment_txs` and only then sends it.
3. It asks the network about every open transaction, also after a restart and during an outage, and before anything new is signed. Payments of main deposits go first here too. `unknown` and `pending` are sent again unchanged, `confirmed` closes it.

Rules that must not be broken:

- **One at a time.** The next payment from the same address starts when nothing from the previous one is waiting to get into a block. The nonce is always the next free one according to the network, and when the node that answers does not know yet that the last transaction used its nonce, nothing is signed. A stuck ETH or BTC transaction holds back the next ones. On Bitcoin the change of a payout can be spent only once it is in a block, and until the previous payout is in a block nothing else leaves the wallet, however many coins it has. So payouts go out one a block, about every 10 minutes, and the time each has for its confirmation starts only when it is sent. Several coins in the wallet do not make it faster, they only keep a payout possible when one of them cannot be used. As long as the transaction of a `failed` payment is waiting to get into a block, `GET /health` returns `QUEUE_STUCK` with the network. The owner replaces it with the local `tools/unstick` script, which saves nothing to the database. The replacement pays the same to the same address with a higher fee. On Bitcoin it spends the same coins, and a refund sends less by as much as the fee goes up, because its deposit is all it may spend. A new fee over the ceiling of 50 satoshi for a virtual byte is refused with the amount and with who would pay it, and only `--above-fee-ceiling` allows it. A collection of funds sends less too, by as much as the fee goes up, so its address pays the same in total and a deposit that waits there for its refund is not touched; when the fee goes up by the whole amount or more, the script refuses.
- **One confirmation on Bitcoin** is an accepted risk. When a block with a deposit is replaced after the payout was sent, the payout is not taken back. When a block with a payout is replaced, the network usually puts it into a later one by itself. When nobody has it any more, the owner sends its `raw_tx` again. That works as long as its coins are there: none of the next 20 payouts spends them, but a coin that was itself the change of a lost payout comes back only after that payout, so the owner sends the oldest one first. After more than 20 payouts the coins may be spent, and then the owner pays by hand.
- **One payment, one transaction.** We never sign a second one, so the same payment will not go out twice.
- **Before signing**, `sign` checks that the transfer will go through. When it will not, nothing is created, and the payment waits until `next_attempt_at`: 1, 10 and 60 minutes. Then `failed`.
- **After signing** we send the same transaction on every loop pass until it is `confirmed`. `reverted`, `dead`, `RejectedError` or an hour without confirmation (`confirm_deadline`) give `failed` to the payment. On Bitcoin it is 3 hours (`SLOW_CONFIRM_SECONDS`), because blocks on signet can be an hour apart. Until then the next payouts from the wallet wait, the money of the swap stays reserved and `QUEUE_STUCK` is not shown yet. A failed payout or refund fails its swap. A failed example deposit does so only when it can never arrive, see "Example swap". An "already known" kind of response is not `RejectedError`: the network has the transaction, and `tx_state` tells the rest.
- **After a `failed` payment** the system sends nothing for it (FR-29). Before a manual payout the owner checks in the explorer that the transaction did not go through.
- **After `failed`** a swap sends nothing new, further deposits included. The money stays on the deposit address, and the page tells the user to contact us about it (FR-26, FR-29). The address is no longer watched, so only a deposit found by a read that was already under way is still recorded, and its console line says the same. A further refund that was already signed and sent is followed to its end, like any sent transaction.
- **Further refunds wait** while the swap is `refunding`, and go out once its own refund is confirmed. They never change the status, also when they fail: the swap records the error and the money stays on the address. One queued before the swap turned into a refund waits too.
- **At most 10 further deposits** of a swap are returned (`further_deposits`), because anybody can send thousands of tiny ones to an address. What counts is the order in which the deposits of a swap were saved: the first 11 are the main one and 10 further ones, whatever their amount and fate, and a new main deposit changes nothing about it. The read that saves the 11th also sets `is_deposit_limit_reached` and adds one console line, in the same database transaction. The rest of that read is not saved, the address is not watched any more, and the API tells the page to show the notice. The money stays on the address and the owner returns it manually. Refunds of the first 10 go on to their end.
- **A deposit over the limit**, saved by an older copy that did not know the limit, is never asked about, signed for or given the place of a lost main deposit. Only one that an older copy already made the main one is followed as such.
- **When the main deposit is lost after the limit**, a new one from the user is not seen. One of the first 10 takes its place, or the swap fails after the 24 hours. Both ways the page says that further deposits are not returned and whom to write to, so the money waits for the owner and is not lost.
- **Dust in the Bitcoin wallet.** Anybody can send so many tiny outputs to the payout wallet that the provider no longer lists its coins, or lists them in an answer over 4 MB. Payouts then spend the change of the last 3 payouts (`known_payouts`), found by their transactions. When that is too little, the payout waits, no swap fails because of it, and `PROVIDER_DOWN` shows after 10 minutes. The owner then sends the large coins of the wallet, which an own node or another explorer shows, to the same address in one transaction, or changes the provider.
- **Fund collection** takes the whole balance of the address of a `completed` swap, once its watch is over (see "Deadlines and outages"), its address can be read and no deposit is waiting for confirmation or refund. It skips addresses where a refund failed, also one smaller than the fee, or the limit of further deposits was reached. All this is checked when the collection is queued and again, under the lock of the swap, when its transaction is saved.
- **A lost further deposit** (`dead`, `reverted`, or without confirmations past its `confirm_deadline`) does not hold back the collection. It may still come back, so with such a deposit only the amount of the main deposit is taken, and only when the address holds at least that much. The rest pays for the refund of the one that came back.
- **What the whole balance is.** The amount is the balance with all the required confirmations when the collection is queued. What nobody returns goes along with it: transfers from contracts and programs (FR-20), Solana deposits too small to be looked for, and deposits that came after the watch ended and are confirmed before that moment. When that is more than the main deposit, the log says how much more, so the owner can return it. When a lost deposit keeps the collection to the main amount, the log says how much is left on the address. Money that comes later stays on the address, and so do tokens and what is left of the fee.
- **A collection belongs to nobody's swap page.** It adds no console line, never changes the swap and counts neither in the reservations nor in the daily limit. Of each network only one at a time is queued or sent, so many finished swaps do not use up the requests of the provider. One that waits for a retry or for a refund holds back nobody. When the network does not tell the balance of an address, the next pass goes on to the next address, and a collection that gets no answer from `sign` while `check_testnet` answers uses up an attempt.
- **A failed collection** is tried again as a new payment after a day (`retry_seconds`), up to 3 times in all (`tries`), but only when no transaction was signed for it. Once one was signed, the address is not collected again, whatever happened to that transaction: on Ethereum `dead` means that another one went through, for example from `tools/unstick`, and what the address holds then came later or waits for a refund. When a Solana collection expires, its money stays on the address for the owner. A transaction that was given up but can still go through is asked about every 10 minutes (`given_up_check_seconds`), and until it ends nothing else leaves that address, like after any other stuck transaction.

How the system tells a failure from a delay:

- `ProviderUnavailableError` never uses up an attempt of a payout or a refund, and neither does a call that ran out of time or lost its connection, because we cannot tell whose fault it is. Such a payment is tried again on every pass, after which the others go on. Any other unexpected error from `sign` uses up an attempt, but only when `check_testnet` answers right after it. When it does not, the network is down and the pass ends.
- A signed transaction whose values the database refuses to save is never sent and uses up an attempt. A database that fails for another reason uses up none.
- A transaction that is in a block gets a new hour from every answer that says so, because it only waits for confirmations.
- `RejectedError` gives `failed` when the network has refused the transaction on 120 passes, about 10 minutes, and all that time does not know it. A node that lags behind also refuses and does not know a transaction that went through. One accepted send starts the count again, and a transaction that was ever in a block is not counted.
- The transaction of a `failed` payment is still asked about, but not sent. When it goes through after all, `payment_txs.state` says `confirmed` and an error is logged, while the payment and the swap stay `failed`.

### Deadlines and outages

- We check deadlines only at the end of a read that reached the last block, and compare them with the time that read started. After a break we first catch up on deposits, and only then close swaps.
- We save `watch_cursor`, and `read_through`, the start of that read, together with the found deposits, in one database transaction. The older `cursor` is left to a copy from before the watching of finished swaps, so it cannot read past a deposit that the new copy has not seen.
- **The end of a watch.** `read_through` is the time a read started, but the newest block that read saw can be up to 2 minutes older. So a watch is over only when `read_through` is more than 5 minutes (`watch_margin_seconds`) past `watch_until`. The margin is longer than `newest_block_seconds` and `newest_slot_seconds`, and a test keeps it so. Until then the address is still read, a deposit found there is returned, and nothing is collected. Both use the same condition.
- **An address that cannot be read** (`unread`, only on Bitcoin) is saved in `swaps.unread_since` and `swaps.unread_at`, the first and the last failed try, so a restart or another copy goes on from there. Nobody knows whether its swap was paid, so the swap neither expires nor counts a lost deposit as gone, and nothing is collected from it. When the address answers again, everything found there counts as if it had been read all along, so a deposit made on time is paid out. After 10 minutes of failed tries `/health` shows `PROVIDER_DOWN` and the log names the swap. When two copies disagree, the one that can read the address wins and there is no alarm. The time runs only from one failed try to the next, and a break between two of them, such as an outage or a stopped server, counts for at most 5 minutes (`unread_break_seconds`), because `unread_since` moves forward by the rest. So nothing fails during an outage, or after it before its own address failed again. After 6 hours of such time (`unread_seconds`), when the deadline has passed too, the swap fails with `no_confirmations` and gives back its place among the active ones, and a finished swap is no longer watched once its watch is over as well. The owner then looks at the address in an explorer and pays by hand: such swaps are those with `unread_since` and a final status.
- A main deposit without the required confirmations at its `confirm_deadline`, 24 hours after it was detected, fails the swap (FR-19). An answer that it is confirmed always wins over the deadline. The deadline is checked at the end of a complete read, against the time that read started, and only when the network answered about every deposit of the swap that has no payment. An `unknown` younger than a minute is not such an answer, and neither is a first answer of `dead`, so a replacement that has just arrived is not missed.
- A pass asks first about the swaps with the fewest waiting deposits, so many deposits of one swap do not use up the requests that another one needs.
- `confirm_deadline` of a deposit moves by itself like the one of a payment: a break between two answers (`answered_at`) counts for at most a minute.
- A further deposit without confirmations is asked about on every pass until its `confirm_deadline`, and then once an hour (`lost_check_seconds`). It is never given up, so one that comes back later, also after the address is no longer watched, is still refunded.
- `confirm_deadline` of a payment moves on its own too: the hour starts with the first answer about the transaction, and a break between two answers (`answered_at`) counts for at most a minute, also when the service itself was off.
- **When a network is down.** The deposit loop decides it, for every copy, in `chain_state`. A read that ends with `ProviderUnavailableError`, runs out of time, loses its connection or finds a node that stands still sets `silent_since`. When the reads go on like that for a minute (`outage_seconds`), `down_since` gets the time of the first one. The first read that gets a current answer, in any copy, clears both. So one failed request closes nothing, a provider that answers at least once a minute is never down, and a copy that alone cannot reach the provider closes nothing either. An error in our own code is not an outage.
- **While it is down**, a swap that has it on either side is refused with `PROVIDER_DOWN`, before the bot check, and `GET /quote` names it in `down_network`, so the form says it before anything is filled in. When both are down, the one of the deposit is named. Nothing new is signed there, because a node that stands still gives old balances and, on Solana, a blockhash that is already expired. Transactions already sent are still asked about and sent again, except collections of funds, for which nobody waits, and one that is confirmed or failed ends as usual, but `unknown` and `pending` count neither towards the hour nor as a refusal. A Solana payment signed shortly before or in the first minutes of an outage can expire during it, and then it ends as `failed` like any `dead` one. After a read of a node that stands still no deposit is asked about, so its 24 hours stop. The other network works on: a swap that waits only for it goes on.
- **When it comes back**, `next_attempt_at` of its payments in `retry_wait` moves by the outage time, in the transaction that clears `down_since`, so the wait goes on where it stopped. No retry is moved to later than the longest retry wait from that moment, so one saved during the outage by an older copy that does not know about outages does not wait for the whole outage, and none is moved backwards. One that was due before the outage does not move. Nothing else is moved: `confirm_deadline` moves by itself, and `payment_txs` is not touched, so no payment is signed twice.
- **The 2 hours for a deposit do not move**, and so a fixed rate is not held any longer than promised. A deposit made during the outage is found by the first complete read, which comes before any swap is closed, and is on time.
- An outage does not block the application startup: the loops of that network wait until `check_testnet` passes, and every failed repeat of that check counts like a failed read. An outage from before a restart lasts until the first good read, so on Render the network can stay closed for the 3 minutes in which the loops wait. A network that turns out not to be a testnet stops the startup, or the running application when it answers only later.

### Two copies at once

During a deployment the old and the new copy run side by side for a while. So that both do not send money at once, the loops, except prices, start with a delay of `WORKERS_START_DELAY_SECONDS`: 180 on Render (set in `render.yaml`), 0 locally and in tests. The API works right away. Migrations must not break the old copy, and each copy has at most 6 database connections, because Supabase Free allows 15 by default. We connect to Supabase through the pooler in session mode. A copy told to stop gives open requests, and then the current pass of each network loop, up to 10 seconds to finish, starts no new pass and closes its connections, all within the 30 seconds after which Render kills it. Do not roll back to a version before US-07 while further refunds are queued, waiting for a retry or sent, because that version fails a swap in `paying_out` when such a refund dies; fix forward instead. The same goes for a version before US-20 once a collection was sent. Do not roll back to a version before US-16 while a faucet claim is `sent`, or `failed` with a transaction that can still go through. A `confirmed` claim is safe. One that is `queued` or waits for a retry is safe for a version from US-20 on, and stops an older one. A copy that meets a payment of a kind only a newer version knows skips it while it is `queued` or waits for a retry, so the payments of users go on. One that is `sent`, or `failed` with a transaction that can still go through, stops all payments of that network in that copy, because the copy cannot tell which address it leaves from, and only one payment at a time may leave an address. After a `confirmed` collection a version before US-20 takes it for the last transaction of the payout wallet, so on Ethereum it compares the nonce of that wallet with the one of a deposit address: it does not notice a node that is behind, and it signs no payout while the payout wallet has not sent more transactions than that address. The same goes for a version before US-17: a `queued` or waiting `example_deposit` is skipped, a `sent` one, or a `failed` one that can still go through, stops all Ethereum payments in that copy, and after a `confirmed` one it takes it for the last transaction of the payout wallet, so on Ethereum it compares the nonce of that wallet with the one of the test wallet: it does not notice a node that is behind, and it signs no payout while the payout wallet has not sent more transactions than the test wallet. Do not roll back to a version before US-25 while a swap with BTC is open: that version neither watches its deposit nor sends its payout, and it stops at the other side of the swap, because it does not know the asset.
