import asyncio
from base64 import b64encode
from typing import TYPE_CHECKING

from cambista.chains.base import AmountBelowFeeError, OwnAddresses, ProviderUnavailableError, RejectedError, TxKind, TxState
from cambista.chains.sol.answers import BALANCE, EPOCH, NUMBER, SIGNATURE, STATUSES
from cambista.chains.sol.deposit_reader import DepositReader
from cambista.chains.sol.history import Entry, SolanaHistory
from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.provider import CONFIRMED, FINALIZED, FailedSimulationError
from cambista.chains.sol.refusal import is_refusal
from cambista.chains.sol.sent import Sent
from cambista.chains.sol.signer import Payment, SolanaSigner

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from decimal import Decimal

    from solders.keypair import Keypair

    from cambista.chains.base import Cursor, Deposit, Reading, SignedTx, Transfer, WatchedAddresses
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
        return from_lamports(await self._provider.in_time(self._lamports(address, self._last_confirmed_slot, FINALIZED)))

    async def sign(self, transfer: Transfer) -> SignedTx:
        return await self._provider.in_time(self._sign(transfer))

    async def tx_state(self, tx: SignedTx) -> TxState:
        return await self._provider.in_time(self._sent_state(Sent.read(tx.chain_data)))

    async def transfer_fee(self, transfer: Transfer) -> Decimal:
        return from_lamports(await self._provider.in_time(self._fee_of(transfer)))

    async def deposit_state(self, deposit: Deposit) -> TxState:
        return await self._provider.in_time(self._known_state(deposit.tx_hash))

    async def broadcast(self, tx: SignedTx) -> None:
        sent = Sent.read(tx.chain_data)
        settings = {"encoding": "base64", "preflightCommitment": "confirmed", "minContextSlot": sent.slot}

        try:
            await self._provider.in_time(self._provider.ask(SIGNATURE, "sendTransaction", b64encode(tx.raw_tx).decode(), settings))
        except FailedSimulationError as error:
            if is_refusal(error.problem):
                raise RejectedError(str(error)) from None

            if error.problem != ALREADY_THERE:
                raise

    async def find_deposits(self, addresses: WatchedAddresses, cursor: Cursor | None) -> Reading:
        return await self._deposits.read(addresses, cursor)

    async def close(self) -> None:
        await self._provider.close()

    async def _lamports(self, address: str, since_slot: int, level: Mapping[str, str]) -> int:
        return (await self._provider.seen(BALANCE, "getBalance", address, level, since_slot=since_slot)).value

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

    async def _sent_state(self, sent: Sent) -> TxState:
        state = await self._known_state(sent.signature)

        if state.kind is TxKind.UNKNOWN and await self._can_never_go_through(sent):
            return TxState(TxKind.DEAD)

        return state

    async def _can_never_go_through(self, sent: Sent) -> bool:
        newest = await self._provider.ask(EPOCH, "getEpochInfo", FINALIZED)

        if newest.block_height <= sent.last_valid_block_height + self._config.expiry_margin_blocks:
            return False

        question = {**WITH_HISTORY, **FINALIZED, "minContextSlot": newest.slot}
        status = await self._provider.seen(STATUSES, "getSignatureStatuses", [sent.signature], question, since_slot=newest.slot)

        if status.value[0] is not None:
            return False

        return not await self._history.holds(sent.sender, Entry(sent.signature, sent.slot), newest.slot)

    async def _slot_of_the_last(self, chain_data: Mapping[str, str] | None) -> int:
        if chain_data is None:
            return 0

        last = Sent.read(chain_data)
        status = await self._status(last.signature)

        if status is not None and status.level == "finalized":
            return status.slot

        if status is None and await self._can_never_go_through(last):
            return 0

        message = f"The provider is behind: it does not know yet how {last.signature} ended"
        raise ProviderUnavailableError(message)

    def _keypair(self, from_index: int | None) -> Keypair:
        return self._payout_keys.keypair(0) if from_index is None else self._deposit_keys.keypair(from_index)

    async def _fee_of(self, transfer: Transfer) -> int:
        sender = str(self._keypair(transfer.from_index).pubkey())
        lifetime = await self._signer.lifetime(self._last_confirmed_slot)

        return (await self._signer.raised_fee(sender, self.payout_address(), lifetime)).lamports

    async def _sign(self, transfer: Transfer) -> SignedTx:
        keypair = self._keypair(transfer.from_index)
        sender = str(keypair.pubkey())
        lamports = to_lamports(transfer.amount)
        level = CONFIRMED if transfer.takes_fee_from_amount else FINALIZED
        lifetime = await self._signer.lifetime(max(self._last_confirmed_slot, await self._slot_of_the_last(transfer.after)))
        held, fee, smallest = await asyncio.gather(
            self._lamports(sender, lifetime.slot, level),
            self._signer.raised_fee(sender, self.payout_address(), lifetime),
            self._provider.ask(NUMBER, "getMinimumBalanceForRentExemption", 0),
        )

        if held < lamports:
            message = f"{sender} holds {from_lamports(held)} SOL, less than {transfer.amount}"
            raise RejectedError(message)

        if transfer.takes_fee_from_amount:
            remainder = held - lamports
            lamports += (remainder if remainder < smallest else 0) - fee.lamports

            if lamports <= 0 or held - fee.lamports < smallest:
                message = (
                    f"{sender} holds {from_lamports(held)} SOL, too little to pay the fee of {from_lamports(fee.lamports)} from {transfer.amount}"
                )
                raise AmountBelowFeeError(message)

        payment = Payment(sender, transfer.to_address, lamports, fee.unit_price, level)
        await self._signer.check(payment, self.payout_address(), lifetime)

        return self._signer.sign(keypair, payment, lifetime)
