import asyncio
from base64 import b64encode
from typing import TYPE_CHECKING

from cambista.chains.base import AmountBelowFeeError, OwnAddresses, ProviderUnavailableError, RejectedError, TxKind, TxState
from cambista.chains.sol.answers import BALANCE, EPOCH, NUMBER, STATUSES, TEXT
from cambista.chains.sol.deposit_reader import DepositReader
from cambista.chains.sol.history import SolanaHistory
from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.provider import FINALIZED, FailedSimulationError
from cambista.chains.sol.refusal import is_refusal
from cambista.chains.sol.signer import Payment, SolanaSigner

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from decimal import Decimal

    from cambista.chains.base import Cursor, Deposit, SignedTx, Transfer
    from cambista.chains.sol.answers import Status
    from cambista.chains.sol.keys import SolanaKeys
    from cambista.chains.sol.provider import SolanaProvider
    from cambista.config import SolanaConfig

ALREADY_THERE = "AlreadyProcessed"
WITH_HISTORY = {"searchTransactionHistory": True}


class SolanaNetwork(OwnAddresses["SolanaKeys"]):
    def __init__(
        self,
        provider: SolanaProvider,
        payout_keys: SolanaKeys,
        deposit_keys: SolanaKeys,
        address_check: Callable[[str], bool],
        config: SolanaConfig,
    ) -> None:
        super().__init__(payout_keys, deposit_keys, address_check)
        self._provider = provider
        self._config = config
        self._history = SolanaHistory(provider, config.signatures_at_once)
        self._deposits = DepositReader(provider, self._history, config)
        self._signer = SolanaSigner(provider, config)
        self._last_confirmed_slot = 0

    async def check_testnet(self) -> None:
        await self._provider.in_time(self._provider.check_genesis(self._config.genesis_hash))

    async def balance(self, address: str) -> Decimal:
        return from_lamports(await self._provider.in_time(self._lamports(address, self._last_confirmed_slot)))

    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._provider.in_time(self._sign(transfer))

    async def tx_state(self, tx: SignedTx) -> TxState:
        return await self._provider.in_time(self._sent_state(tx.chain_data))

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return await self._provider.in_time(self._known_state(deposit.tx_hash))

    async def broadcast(self, tx: SignedTx) -> None:
        self._deposits.expect_money_to_leave(tx.chain_data["from"])
        settings = {"encoding": "base64", "preflightCommitment": "finalized", "minContextSlot": int(tx.chain_data["slot"])}

        try:
            await self._provider.in_time(self._provider.ask(TEXT, "sendTransaction", b64encode(tx.raw_tx).decode(), settings))
        except FailedSimulationError as error:
            if is_refusal(error.problem):
                raise RejectedError(str(error)) from None

            if error.problem != ALREADY_THERE:
                raise

    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> tuple[list[Deposit], Cursor]:
        found = await self._deposits.read(addresses, cursor)

        return found.deposits, found.cursor

    async def close(self) -> None:
        await self._provider.close()

    async def _lamports(self, address: str, since_slot: int) -> int:
        return (await self._provider.seen(BALANCE, "getBalance", address, FINALIZED, since_slot=since_slot)).value

    async def _status(self, signature: str) -> Status | None:
        return (await self._provider.seen(STATUSES, "getSignatureStatuses", [signature], WITH_HISTORY)).value[0]

    async def _known_state(self, signature: str) -> TxState:
        status = await self._status(signature)

        if status is None:
            return TxState(TxKind.UNKNOWN)

        if status.level != "finalized":
            return TxState(TxKind.PENDING)

        self._last_confirmed_slot = max(self._last_confirmed_slot, status.slot)

        return TxState(TxKind.CONFIRMED if status.err is None else TxKind.REVERTED, 1)

    async def _sent_state(self, chain_data: Mapping[str, str]) -> TxState:
        state = await self._known_state(chain_data["signature"])

        if state.kind is TxKind.UNKNOWN and await self._can_never_go_through(chain_data):
            state = TxState(TxKind.DEAD)

        if state.kind in {TxKind.CONFIRMED, TxKind.REVERTED, TxKind.DEAD}:
            self._deposits.no_more_money_leaves(chain_data["from"], self._last_confirmed_slot)

        return state

    async def _can_never_go_through(self, chain_data: Mapping[str, str]) -> bool:
        newest = await self._provider.ask(EPOCH, "getEpochInfo", FINALIZED)

        if newest.block_height <= int(chain_data["last_valid_block_height"]) + self._config.expiry_margin_blocks:
            return False

        question = {**WITH_HISTORY, **FINALIZED, "minContextSlot": newest.slot}
        status = await self._provider.seen(STATUSES, "getSignatureStatuses", [chain_data["signature"]], question, since_slot=newest.slot)

        if status.value[0] is not None:
            return False

        sent = await self._history.between(chain_data["from"], int(chain_data["slot"]), newest.slot)

        return chain_data["signature"] not in {entry.signature for entry in sent.new}

    async def _slot_of_the_last(self, chain_data: Mapping[str, str] | None) -> int:
        if chain_data is None:
            return 0

        status = await self._status(chain_data["signature"])

        if status is not None and status.level == "finalized":
            return status.slot

        if status is None and await self._can_never_go_through(chain_data):
            return 0

        message = f"The provider is behind: it does not know yet how {chain_data['signature']} ended"
        raise ProviderUnavailableError(message)

    async def _sign(self, transfer: Transfer) -> SignedTx:
        keypair = self._payout_keys.keypair(0) if transfer.from_index is None else self._deposit_keys.keypair(transfer.from_index)
        sender = str(keypair.pubkey())
        lamports = to_lamports(transfer.amount)
        lifetime = await self._signer.lifetime(max(self._last_confirmed_slot, await self._slot_of_the_last(transfer.after)))
        held, fee, smallest = await asyncio.gather(
            self._lamports(sender, lifetime.slot),
            self._signer.raised_fee(sender, transfer.to_address, lifetime),
            self._provider.ask(NUMBER, "getMinimumBalanceForRentExemption", 0),
        )

        if held < lamports:
            message = f"{sender} holds {from_lamports(held)} SOL, less than {transfer.amount}"
            raise RejectedError(message)

        if transfer.from_index is not None:
            remainder = held - lamports
            lamports += (remainder if remainder < smallest else 0) - fee.lamports

            if lamports <= 0 or held - fee.lamports < smallest:
                message = (
                    f"{sender} holds {from_lamports(held)} SOL, too little to pay the fee of {from_lamports(fee.lamports)} from {transfer.amount}"
                )
                raise AmountBelowFeeError(message)

        payment = Payment(sender, transfer.to_address, lamports, fee.unit_price)
        await self._signer.check(payment, lifetime)

        return self._signer.sign(keypair, payment, lifetime)
