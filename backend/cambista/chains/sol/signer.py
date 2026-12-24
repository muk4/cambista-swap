import asyncio
from base64 import b64encode
from dataclasses import dataclass, replace
from decimal import ROUND_UP, Decimal
from statistics import median_low
from typing import TYPE_CHECKING

from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

from cambista.chains.base import ProviderUnavailableError, RejectedError, SignedTx, answer_within
from cambista.chains.sol.answers import BLOCKHASH, MESSAGE_FEE, RECENT_FEES, SIMULATION
from cambista.chains.sol.lamports import from_lamports
from cambista.chains.sol.provider import FINALIZED, NodeBehindError
from cambista.chains.sol.refusal import is_refusal

if TYPE_CHECKING:
    from collections.abc import Mapping

    from solders.keypair import Keypair

    from cambista.chains.sol.provider import SolanaProvider
    from cambista.config import SolanaConfig

MICRO_LAMPORTS = 1_000_000
UNKNOWN_BLOCKHASH = "BlockhashNotFound"
CLEAR_TROUBLE = (RejectedError, NodeBehindError)


@dataclass(frozen=True)
class Lifetime:
    blockhash: str
    last_valid_block_height: int
    slot: int


@dataclass(frozen=True)
class Fee:
    lamports: int
    unit_price: int


@dataclass(frozen=True)
class Payment:
    sender: str
    to_address: str
    lamports: int
    unit_price: int
    level: Mapping[str, str]


class SolanaSigner:
    def __init__(self, provider: SolanaProvider, config: SolanaConfig) -> None:
        self._provider = provider
        self._config = config

    async def lifetime(self, since_slot: int) -> Lifetime:
        latest = await self._provider.seen(BLOCKHASH, "getLatestBlockhash", FINALIZED, since_slot=since_slot)

        return Lifetime(latest.value.blockhash, latest.value.last_valid_block_height, latest.context.slot)

    async def raised_fee(self, sender: str, to_address: str, lifetime: Lifetime) -> Fee:
        plain = b64encode(bytes(self._message(Payment(sender, to_address, 1, 0, FINALIZED), lifetime))).decode()
        base, recent = await asyncio.gather(
            self._provider.seen(MESSAGE_FEE, "getFeeForMessage", plain, FINALIZED, since_slot=lifetime.slot),
            self._provider.ask(RECENT_FEES, "getRecentPrioritizationFees"),
        )

        if base.value is None:
            message = "The provider gave no fee, because it does not know the blockhash"
            raise ProviderUnavailableError(message)

        market_price = median_low([block.unit_price for block in recent] or [0])
        market = base.value + Decimal(market_price * self._config.compute_units) / MICRO_LAMPORTS
        raised = int((market * self._config.fee_multiplier).to_integral_value(ROUND_UP))

        return Fee(raised, (raised - base.value) * MICRO_LAMPORTS // self._config.compute_units)

    async def check(self, payment: Payment, own_address: str, lifetime: Lifetime) -> None:
        trouble = await self._trouble(payment, lifetime)

        if trouble is not None and not isinstance(trouble, CLEAR_TROUBLE):
            own = replace(payment, to_address=own_address)
            trouble, own_trouble = await asyncio.gather(self._trouble(payment, lifetime), self._trouble(own, lifetime))

            if isinstance(trouble, ProviderUnavailableError) and (own_trouble is None or isinstance(own_trouble, RejectedError)):
                trouble = self._blamed_on_the_receiver(payment, trouble)

        if trouble is not None:
            raise trouble

    def sign(self, keypair: Keypair, payment: Payment, lifetime: Lifetime) -> SignedTx:
        blockhash = Hash.from_string(lifetime.blockhash)
        signed = Transaction([keypair], self._message(payment, lifetime), blockhash)
        signature = str(signed.signatures[0])
        chain_data = {
            "from": payment.sender,
            "signature": signature,
            "slot": str(lifetime.slot),
            "last_valid_block_height": str(lifetime.last_valid_block_height),
        }

        return SignedTx(signature, bytes(signed), chain_data, from_lamports(payment.lamports))

    def _blamed_on_the_receiver(self, payment: Payment, trouble: ProviderUnavailableError) -> ProviderUnavailableError | RejectedError:
        if isinstance(trouble, NodeBehindError):
            return trouble

        return RejectedError(f"Only a transfer to {payment.to_address} cannot be checked: {trouble}")

    async def _trouble(self, payment: Payment, lifetime: Lifetime) -> ProviderUnavailableError | RejectedError | None:
        try:
            problem = await answer_within(self._config.check_seconds, self._simulated(payment, lifetime))
        except ProviderUnavailableError as error:
            return error

        if problem is None:
            return None

        if is_refusal(problem):
            return RejectedError(f"A transfer of {from_lamports(payment.lamports)} SOL to {payment.to_address} would fail: {problem}")

        kind = NodeBehindError if problem == UNKNOWN_BLOCKHASH else ProviderUnavailableError

        return kind(f"The provider could not simulate the transfer: {problem}")

    async def _simulated(self, payment: Payment, lifetime: Lifetime) -> object:
        unsigned = b64encode(bytes(Transaction.new_unsigned(self._message(payment, lifetime)))).decode()
        question = {**payment.level, "encoding": "base64", "sigVerify": False}

        return (await self._provider.seen(SIMULATION, "simulateTransaction", unsigned, question, since_slot=lifetime.slot)).value.err

    def _message(self, payment: Payment, lifetime: Lifetime) -> Message:
        sender = Pubkey.from_string(payment.sender)
        receiver = Pubkey.from_string(payment.to_address)
        instructions = [
            set_compute_unit_limit(self._config.compute_units),
            set_compute_unit_price(payment.unit_price),
            transfer(TransferParams(from_pubkey=sender, to_pubkey=receiver, lamports=payment.lamports)),
        ]

        return Message.new_with_blockhash(instructions, sender, Hash.from_string(lifetime.blockhash))
