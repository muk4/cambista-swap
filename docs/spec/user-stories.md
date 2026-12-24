# User stories: cambista-swap

Version 1.7 - 2026-12-23. English copy of the approved Polish original.

Every story gives something that can be run and shown. They come from the [PRD](prd.md) and the [architecture](architecture.md) 1.5. The numbers under "Screens" are the pictures from the "Screens" section at the end of PRD 1.6.

## Order

A story or task can start when everything in its "After" column is finished. A cleanup goes before any other new task. Stage 1 ends with US-24.

| Number | What it delivers | After |
|---|---|---|
| T-01 | Accounts and keys | - |
| T-02 | Repository skeleton | - |
| US-01 | The page works on the internet | T-01, T-02 |
| US-02 | Swap quote | US-01 |
| US-03 | Creating a swap | US-02 |
| US-04 | The whole swap from deposit to payout | US-03 |
| US-05 | Fund reservation and limits | US-04 |
| T-03 | Cleanup after the foundation | US-05 |
| US-06 | Refund for a wrong amount | US-04 |
| US-07 | Expiry and late deposits | US-06 |
| US-08 | Failed payout | US-06 |
| US-09 | A deposit that disappeared | US-07 |
| T-04 | Cleanup after refunds and errors | US-08, US-09 |
| US-11 | Ethereum | US-08 |
| US-12 | Solana | US-08 |
| US-13 | Network provider outage | US-08, US-09 |
| US-14 | Deployment without lost swaps | US-04 |
| T-05 | Cleanup after the real networks | US-11 to US-14 |
| US-15 | Deposit from a phone | US-11, US-12 |
| US-16 | Test coins | US-05, US-11, US-12, US-22 |
| US-17 | Example swap | US-05, US-11, US-12 |
| US-18 | Returning to a swap | US-07, US-11 |
| US-19 | Explanation pages | US-03 |
| US-20 | Collecting funds | US-09 |
| US-21 | Alert when coins are running out | US-05, US-11, US-12, US-19 |
| US-22 | Abuse protection | US-03 |
| T-06 | Cleanup before the launch | T-03, T-04, T-05, US-15 to US-22 |
| US-24 | Stage 1 launch | T-06 |
| US-25 | Bitcoin | US-24 |
| US-26 | All pairs and the rest of the page | US-25 |
| T-07 | Cleanup after Bitcoin | US-26 |

The numbers under "Tests" are items from the list of test scenarios. They are in [test-scenarios.md](test-scenarios.md).

## Technical tasks

### T-01 Accounts and keys

This is the only task the owner does before the AI starts. Without it the AI gets stuck on the first story.

- [ ] A public repository on GitHub.
- [ ] Accounts: Render, Supabase, Cloudflare (Pages, Turnstile, statistics), Alchemy, UptimeRobot.
- [ ] Keys entered as environment variables in Render and as secrets in GitHub, never in the code.
- [ ] Two separate test seeds: the payout wallet and the deposit addresses. A copy is kept outside the server.
- [ ] Test ETH and SOL in the payout wallet, and ETH also on the test wallet, which is the first address from the deposit seed. BTC only before stage 2.

### T-02 Repository skeleton

- [ ] The repository has `AGENTS.md` and `REVIEW.md`, and in `docs/spec/` the PRD, architecture and test scenarios.
- [ ] The frontend has the Biome and TypeScript rules from the `yt-anti-repeat` repository.
- [ ] The backend has Ruff, Pyright in strict mode and import-linter, with set thresholds.
- [ ] One command, `npm run check`, runs linters, types, duplication checks and fast tests for both languages.
- [ ] GitHub Actions does the same and blocks the merge when something does not pass.
- [ ] Deliberately broken code in each language is rejected.

### T-03 to T-07 Cleanup

Five tasks with the same conditions, one for each group of stories.

- [ ] Behaviour does not change. Tests pass without changes, apart from renames.
- [ ] Duplication, unused code and unnecessary layers are gone.
- [ ] Functions closest to the linter limits are simplified.
- [ ] Names match the architecture and each other.
- [ ] Every rule suppression in the code is still needed.
- [ ] When there is nothing to clean up, the task is closed with a short justification.

## Foundation

First the whole swap works on in-memory networks. Real networks come later, without changing the logic.

### US-01 The page works on the internet

As the owner I want an empty page and server to work on the internet from the first day, so that hosting problems show up right away.

- [ ] The page opens at a pages.dev address and fetches data from the server on Render.
- [ ] `GET /health` returns "OK", and code 503 when the database is down. The public Supabase API is turned off.
- [ ] Every page has a grey bar "Test network: coins have no value", with the word "Test" in bold.
- [ ] The browser picks the language: Polish or English. The switch is in the header. Amounts always use a dot, e.g. 0.002.
- [ ] When the server is asleep, the page shows "The server is starting, this can take up to a minute".
- [ ] A merged change deploys on its own once tests pass.
- [ ] Verified: the server with the Ethereum and Solana libraries fits in 512 MB, and Kraken responds from Frankfurt.

**After:** T-01, T-02 - **Requirements:** FR-30, FR-33, FR-35 (part) - **Screens:** E-05

### US-02 Swap quote

As a visitor I want to enter an amount and see how much I will get, so that I can decide whether to make a swap.

- [ ] I pick two different assets. At the start it is ETH to SOL and an amount of about 8 USD.
- [ ] I pick a floating rate (3% fee) or a fixed one (4%).
- [ ] The payout amount refreshes every minute, and with a floating rate it is marked "≈".
- [ ] I see the minimum and maximum, from 2 to 50 USD, in the deposit asset. An amount outside the limit is rejected next to the field.
- [ ] The rate comes from a database table refreshed every 60 seconds. When refreshing fails, the last rate stays.

**After:** US-01 - **Requirements:** FR-01, FR-02, FR-03, FR-04, FR-21 - **Screens:** E-01, E-02, E-05

### US-03 Creating a swap

As a visitor I want to create a swap and get its page, so that I know where and how much to deposit.

- [ ] I enter a payout address and a refund address. A wrong address is rejected next to the field. Without a valid Turnstile token the swap is not created (the example swap too).
- [ ] I confirm that my wallet is on a test network.
- [ ] The fixed rate is set the moment "Create swap" is clicked and does not change after that.
- [ ] The swap has a random address `/swap/{guid}` and its own deposit address. An unknown link shows "There is no such swap".
- [ ] The page shows the line "x ETH → y SOL", the steps, the instruction, the address, the amount and the time left until expiry. The warning about real coins sits above the deposit instruction, and the amount in the instruction is larger and bolder.
- [ ] The status and the console refresh every 5 seconds, until Completed, Refunded or Failed. Events are a plain grey log: time and description, no colors, links or transaction hashes.

**After:** US-02 - **Requirements:** FR-05, FR-06, FR-07, FR-08, FR-09, FR-12, FR-13, FR-14 - **Tests:** 25 - **Screens:** E-01, E-02, E-04, E-11, E-23

### US-04 The whole swap from deposit to payout

As a visitor I want to make a deposit and get the other coin, so that I can see the swap really works.

- [ ] A correct deposit leads through "Waiting for confirmations" and "Payout in progress" to "Completed".
- [ ] In every status the page shows the instruction from the table in the PRD, and the actual amounts once the rate is set.
- [ ] The payout is calculated from the amount actually received, with a 2% tolerance.
- [ ] With a floating rate, the rate is set the moment the deposit is confirmed.
- [ ] The signed transaction is saved to the database before sending. A restart at any moment does not produce a second payout.
- [ ] Fast tests control the clock and run on in-memory networks.
- [ ] Locally I fake a deposit with one command and see the whole swap on the page.

**After:** US-03 - **Requirements:** FR-09, FR-17, FR-22, FR-23 - **Tests:** 3, 4, 5 - **Screens:** E-15, E-16, E-18

### US-05 Fund reservation and limits

As a user I want to be sure that the service has coins for me before I deposit anything.

- [ ] A new swap reserves funds for the payout. Reservations take at most 90% of the wallet balance.
- [ ] A reservation is released in every final status.
- [ ] Two swaps at once will not reserve the same money.
- [ ] The maximum in the form takes free funds into account. When there are not enough, the message shows right away, before the click.
- [ ] The limits of 20 active swaps per network and 500 USD of payouts per asset per day work.

**After:** US-04 - **Requirements:** FR-04, FR-07 - **Tests:** 10 - **Screens:** E-04

## Refunds and errors

### US-06 Refund for a wrong amount

As a user who deposited a wrong amount I want to get the money back, so that I lose nothing by mistake.

- [ ] An amount outside the 2% tolerance gives "Refund in progress", and then "Refunded". The steps on the page are Deposit, Refund, Refunded.
- [ ] The page gives the reason "You sent X instead of Y" and the amount actually refunded.
- [ ] A refund is sent after the deposit is confirmed, from the deposit address, minus the network fee.
- [ ] A deposit smaller than the fee ends the swap with the Failed status and the matching text.
- [ ] One deposit never produces both a payout and a refund.

**After:** US-04 - **Requirements:** FR-17, FR-27, FR-28 - **Tests:** 1, 11 - **Screens:** E-20, E-21, E-22

### US-07 Expiry and late deposits

As a user who was too late or deposited twice I want to get the excess back, so that I do not have to worry about time.

- [ ] A swap with no deposit expires after 2 hours.
- [ ] A deposit after expiry, within 6 hours, changes the status to "Refund in progress".
- [ ] The first 10 further deposits of a swap are returned and do not change the status, also for 6 hours after Completed and Refunded. Later ones stay on the address, and the console and the page say so (FR-26). When a further deposit is smaller than the fee, or the refund fails, it stays on the address.
- [ ] After a long break the server first catches up on deposits, and only then closes swaps. A deposit made on time does not end in "Expired".

**After:** US-06 - **Requirements:** FR-16, FR-25, FR-26 - **Tests:** 21, 22 - **Screens:** E-12, E-19, E-20

### US-08 Failed payout

As a user I want a payout never to be sent twice, and when it fails, I want the system to tell me whom to write to.

- [ ] When a transfer cannot be signed (e.g. no funds), the system tries after 1, 10 and 60 minutes, then sets the Failed status. The console shows this.
- [ ] A signed transaction is only resent by the system. When the network rejects it or executes it with an error, when it expires, or when it is not confirmed within an hour, the swap gets the Failed status with no new transaction.
- [ ] After the last attempt the swap has the Failed status and a "Contact us" link, which opens an email with a link to the swap. The system sends nothing more.
- [ ] A failed refund of the main deposit works the same way.
- [ ] A failed signing does not hold back payouts to others. A stuck ETH transaction holds back the next ETH payouts until the owner replaces it.

**After:** US-06 - **Requirements:** FR-23, FR-24, FR-29 - **Tests:** 9 - **Screens:** E-22

### US-09 A deposit that disappeared

As a user whose deposit disappeared from the network I want to be able to deposit again, so that I can finish the same swap.

- [ ] An unconfirmed deposit disappearing does not change the status.
- [ ] The next deposit takes its place, and the amount and the 24 hours are counted again.
- [ ] When the old deposit turns up again, it is returned to the user.
- [ ] A deposit with no confirmations for 24 hours ends the swap with the Failed status.

**After:** US-07 - **Requirements:** FR-18, FR-19 - **Tests:** 18 - **Screens:** E-15, E-22

## Real networks

### US-11 Ethereum

As a visitor I want to send and receive real test ETH, so that I can check the transactions in the explorer.

- [ ] ETH deposits, payouts and refunds work on the Sepolia network, with 6 confirmations.
- [ ] The network fee is calculated before every transaction, and for a payout the service pays it. A payout to a new, empty address works.
- [ ] A failed transfer, tokens and deposits from contracts do not count as a deposit.
- [ ] The fee is 2-3 times higher than the market fee. After a failed signing the queue moves on, and the owner replaces a stuck transaction with the `unstick` script: the same nonce, the same address and amount, a higher fee (a collection of funds instead sends less by as much as the fee goes up). The script runs locally, from the seed copy, and saves nothing to the database.
- [ ] The application does not start when the provider does not point to the Sepolia network.
- [ ] Deposit addresses come from a separate seed, and its copy is kept outside the server.
- [ ] Full tests pass on a local Anvil network, and deployment starts only after them.

**After:** US-08 - **Requirements:** FR-13, FR-20, FR-22, FR-37 - **Tests:** 7, 8, 9, 12, 13 - **Screens:** E-14, E-16

### US-12 Solana

As a visitor I want to send and receive real test SOL, so that I can see a swap between two different networks.

- [ ] SOL deposits, payouts and refunds work on the devnet network, with 1 confirmation (`finalized` level).
- [ ] The page shows a counter like for other networks: 0/1, and 1/1 after finalization.
- [ ] Tokens and failed transfers do not count as a deposit.
- [ ] A transaction that expired gives the Failed status. The system does not sign it again.
- [ ] A second deposit is detected also when the address balance went down.
- [ ] The application does not start when the provider does not point to the devnet network.
- [ ] Full tests pass on a local solana-test-validator network, and deployment starts only after them.

**After:** US-08 - **Requirements:** FR-13, FR-20, FR-22, FR-37 - **Tests:** 6, 9, 14, 15 - **Screens:** E-17

### US-13 Network provider outage

As a user I want my swap to wait out a provider outage, so that it does not end in an error that is not my fault.

- [ ] During an outage a swap with that network cannot be created. I see which one is down.
- [ ] Swaps in progress wait, and the outage time does not count towards the 24 hours for confirmations or the hour for a payout.
- [ ] The application starts even when one network is down.

**After:** US-08, US-09 - **Requirements:** FR-38 - **Tests:** 24 - **Screens:** E-04

### US-14 Deployment without lost swaps

As the owner I want to deploy a new version at any time, so that I do not have to wait for swaps in progress to finish.

- [ ] Two copies running at once do not send the same payment twice.
- [ ] A swap in progress finishes correctly after a deployment.
- [ ] The new copy answers requests right away and has current prices. On Render its loops start after 3 minutes, locally right away.
- [ ] Two copies together fit within the limit of 15 database connections.
- [ ] Verified: during a deployment on Render the old copy stops within 3 minutes of the new one starting.

**After:** US-04 - **Requirements:** FR-23 - **Tests:** 2, 3

## User convenience

### US-15 Deposit from a phone

As a user with a wallet on my phone I want to scan a QR code, so that I do not have to retype the address and amount.

- [ ] The QR code contains the address and the amount, and for ETH also the Sepolia chain ID.
- [ ] Buttons copy the address and the amount. The amount uses a dot, not a comma.
- [ ] Next to them are the network name, a link to the address in the explorer and a warning about real coins.
- [ ] Verified on a phone in at least one wallet for each network.

**After:** US-11, US-12 - **Requirements:** FR-10, FR-11 - **Screens:** E-13, E-14

### US-16 Test coins

As a visitor without test coins I want to get them on the spot, so that I can try a swap right away.

- [ ] I enter an address and get coins worth 10 USD and a link to the transaction.
- [ ] Coins can be claimed once a day per IP address and wallet address.
- [ ] The server checks Turnstile before it sends anything.
- [ ] The faucet does not give out money reserved for swaps.
- [ ] An empty faucet, an exceeded limit and a failed check have their own messages.

**After:** US-05, US-11, US-12, US-22 - **Requirements:** FR-31 - **Tests:** 9, 10, 26 - **Screens:** E-06, E-07, E-08

### US-17 Example swap

As a user without a wallet I want to see a real swap with one click, so that I can try the demo without any preparation.

- [ ] "Show me an example" fills in the form: ETH to SOL, about 2 USD and the test wallet addresses. The button is next to the form and on the "How it works" page.
- [ ] Only the rate type can be changed. "Enter your own details" goes back to the normal form.
- [ ] After "Create swap" the service sends the deposit itself from the ETH test wallet. The deposit screen is the same as in a normal swap, with the message "We are making the deposit for you, you do not need to do anything" at the top.
- [ ] From then on it is a normal swap. The transactions are real and visible in the explorer, and the SOL goes to the test wallet.
- [ ] The ending is the same as in a normal swap.
- [ ] 50 examples in total can be run per day. After that a message is shown, the same one as when the test wallet runs out of ETH.

**After:** US-05, US-11, US-12 - **Requirements:** FR-40 - **Tests:** 28 - **Screens:** E-09, E-18, E-24, E-28

### US-18 Returning to a swap

As a user I want to close the page and come back to the swap later, so that I do not have to wait in front of the screen.

- [ ] The form shows "Return to your last swap". It leads to the last created swap, also one with no deposit. Just opening the form does not clear it.
- [ ] While the swap is in progress, and in the Failed status, I can copy its link.
- [ ] In the other statuses I have "New swap", and after a payout or refund also a link to the explorer.

**After:** US-07, US-11 - **Requirements:** FR-15, FR-39 - **Screens:** E-03, E-15, E-18, E-22

### US-19 Explanation pages

As a visitor I want to read how it works and how to set up a test network, so that I do not have to look for it elsewhere.

- [ ] "How it works" describes the swap and the test network setup for ETH and SOL.
- [ ] "About" briefly describes the demo and links to the code on GitHub.
- [ ] The form links to the test network instructions.
- [ ] Both pages open also when the server is asleep.

**After:** US-03 - **Requirements:** FR-06, FR-32 - **Screens:** E-24, E-25, E-26, E-27 (wallets are added in US-21)

## Maintenance and launch

### US-20 Collecting funds

As the owner I want deposits to return to the payout wallet on their own, so that the test coins do not run out after a few swaps.

- [ ] After a completed swap and 6 hours of watching the address, the whole balance goes to the payout wallet.
- [ ] Collection does not take a deposit that is waiting for confirmation or refund.
- [ ] It skips a balance smaller than the fee and addresses where a refund failed.
- [ ] A lost deposit does not hold back collection forever.

**After:** US-09 - **Requirements:** FR-34 - **Tests:** 19, 20

### US-21 Alert when coins are running out

As the owner I want to see the state of the wallets on the page and get an email when the service is not working or a wallet is nearly empty, so that I can react before users notice.

- [ ] `GET /health` returns for example "LOW: ETH" when the balance drops below 100 USD. It also checks the ETH test wallet, and then the response is "LOW: ETH test". For an hour after an error (any error code, a swap with the Failed status, an unhandled exception, rates not refreshed, a stopped loop) it returns "DEGRADED: [codes]". The code `QUEUE_STUCK` with the network stays as long as a stuck transaction blocks the payout queue.
- [ ] UptimeRobot asks every 5 minutes and sends an email when the word "OK" is missing.
- [ ] These requests keep Render and Supabase from going to sleep.
- [ ] At the bottom of "About" are the service wallets, including the ETH test wallet: balance, value in USD, free funds (payout wallets only), OK or Low, the address with a copy button and a link to the explorer.
- [ ] The page and the email use the same threshold of 100 USD.
- [ ] The server checks balances for the page at most once a minute, no matter how many visitors there are.
- [ ] When the server is asleep, the page opens right away and shows "Checking balances...", and on error "Could not check balances".

**After:** US-05, US-11, US-12, US-19 - **Requirements:** FR-35, FR-41 - **Screens:** E-26, E-27

### US-22 Abuse protection

As the owner I want to limit the number of requests, so that one person does not block the demo for others.

- [ ] More than 120 requests a minute from one IP address gives the message "Too many attempts".
- [ ] The IP address comes from the Render proxy, not from a client header.
- [ ] Other websites cannot call the API from a browser (CORS).

**After:** US-03 - **Requirements:** the limits table and the "Abuse" row in the PRD - **Screens:** E-04

### US-24 Stage 1 launch

As a user I want to open a working demo from a link, so that I can see the result without installing anything.

- [ ] ETH to SOL and SOL to ETH work without manual help.
- [ ] A person with wallets ready creates a swap in 3 minutes.
- [ ] Restarts during swaps produce 0 double payouts.
- [ ] The screens match the mockups on desktop and phone.
- [ ] Full tests pass, there are no keys in the repository, and the README says how to run the project.
- [ ] The cost is 0 PLN, and Alchemy usage stays within the free limit.
- [ ] Cloudflare statistics work, without cookies.

**After:** T-06 - **Screens:** all

## Stage 2: Bitcoin

### US-25 Bitcoin

As a visitor I want to send and receive test BTC, so that I can see a swap on a network that works very differently from Ethereum.

- [ ] Before the adapter is built: verified that mempool.space can handle 80 addresses watched at once.
- [ ] BTC can be picked in the form, and a mainnet address is rejected.
- [ ] BTC deposits, payouts and refunds work on the signet network, with 1 confirmation. The `unstick` script works for BTC too: it spends the same funds with a higher fee.
- [ ] The swap logic has not changed. An adapter, configuration and the BTC choice on the page were added.
- [ ] Bumping the fee in the user's wallet does not break the swap.
- [ ] One transaction can pay to the addresses of two swaps.
- [ ] The application does not start when the provider does not point to the signet network.
- [ ] Full tests pass on a local regtest network, and deployment starts only after them.

**After:** US-24 - **Requirements:** FR-05, FR-18, FR-22, FR-37 - **Tests:** 16, 17 - **Screens:** E-01, E-11, E-15

### US-26 All pairs and the rest of the page

As a visitor I want to have the same conveniences for BTC as for ETH and SOL, so that I can make a swap in any of the six pairs.

- [ ] All 6 pairs work without manual help.
- [ ] The faucet, QR code, `/health`, service wallets and "How it works" cover BTC.

**After:** US-25 - **Requirements:** FR-01, FR-10, FR-31, FR-32, FR-35, FR-41 - **Screens:** E-06, E-11, E-24, E-26, E-27
