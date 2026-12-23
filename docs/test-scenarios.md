# Test scenarios: cambista-swap

Cases found while reviewing the architecture. The rules are in [architecture.md](spec/architecture.md); this file lists the situations that tests must reproduce. Issues refer to them by number, so numbers are never reused.

## Money

1. A payout and a refund of the same deposit are created at the same moment: only one goes through.
2. Two copies of the application sign the same payment: one transaction is saved.
3. A crash between signing, saving and sending: no double payout after the restart.
4. The network rejects a repeated send because the transaction has already gone through: this is not a failed attempt.
5. A node lags behind and does not know a transaction that is already in a block.
6. Solana: the blockhash expires before the transaction gets into a block: the swap gets the Failed status and no new transaction is signed. `dead` is checked at the `finalized` level with a margin of blocks, and a read error is never `dead`.
7. Ethereum: a payment fails while its transaction is still waiting for a block: the queue stays blocked and `GET /health` returns `QUEUE_STUCK` until the owner replaces the transaction with `tools/unstick`.
8. Ethereum: a payment ends as `failed` with no transaction left waiting: the next one gets the next free nonce and the queue moves on.
9. A faucet claim or a payout to an address that does not accept transfers (a contract on Ethereum, the all-ones address on Solana): `Rejected`, and other payouts do not wait. `estimate_gas` on Ethereum, `simulateTransaction` on Solana.
10. Two swaps reserve the same funds at once: the second one gets NO_LIQUIDITY. The same goes for the faucet and its once-a-day limit.
11. A refund after the network fee has gone up: the refund amount goes down, and the page shows `payment_txs.amount`.

## Deposits

12. Ethereum: a failed transfer is in a block (receipt `status` 0) and does not count as a deposit.
13. Ethereum: the network replaces a block. The cursor holds the number and the hash, and when the hash does not match, it steps back 6 blocks.
14. Solana: a refund takes out more than a second deposit brings in, so the balance goes down, and the deposit is still detected.
15. Solana: an address must be left with either zero or at least the rent-exempt minimum, so `sign` adds a smaller remainder to the transfer.
16. Bitcoin: the user raises the fee (RBF), or cancels and pays again. The new deposit becomes the main one.
17. Bitcoin: a transfer from a deposit address spends a specific deposit, and one transaction can pay to the addresses of two swaps.
18. A vanished deposit comes back after a new one has taken its place: it is refunded like any further deposit.
19. A second deposit just before the end of watching the address: the sweep does not take it.
20. A vanished deposit (`dead`, or more than 24 hours with no confirmations) does not hold up the sweep forever.

## Deadlines and outages

21. The service was down for a day: after the start it first catches up on deposits, then closes swaps. A deposit made on time does not end as Expired.
22. A crash between saving the cursor and saving the deposits: no deposit is lost.
24. A network provider is down at the start: the application comes up, and the loops of that network start after `check_testnet`.
25. Console: two events saved at the same time, and the browser sees both.
26. `POST /faucet` waits up to 30 seconds for `tx_hash`, and after that returns a link to the address in the explorer.

## Example

28. Two people click "Create swap" in the example at the same time, and the limit or the ETH test wallet has room for one: one swap is created, and the other person gets `EXAMPLE_LIMIT`.

## To check at the very beginning

- whether the process fits in 512 MB on Render
- whether Kraken responds from Frankfurt
- whether phone wallets read the amount from the QR code
- how long two copies run side by side during a deployment on the free Render plan
- mempool.space limits (before stage 2)
