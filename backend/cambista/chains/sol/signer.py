import asyncio
from base64 import b64encode
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from statistics import median_low
from typing import TYPE_CHECKING

from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

from cambista.chains.base import ProviderUnavailableError, RejectedError, SignedTx
from cambista.chains.sol.answers import BLOCKHASH, MESSAGE_FEE, RECENT_FEES, SIMULATION
from cambista.chains.sol.lamports import from_lamports
from cambista.chains.sol.provider import FINALIZED
from cambista.chains.sol.refusal import is_refusal

if TYPE_CHECKING:
    from solders.keypair import Keypair

    from cambista.chains.sol.provider import SolanaProvider
    from cambista.config import SolanaConfig

MICRO_LAMPORTS = 1_000_000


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


class SolanaSigner:
    def __init__(self, provider: SolanaProvider, config: SolanaConfig) -> None:
        self._provider = provider
        self._config = config

    async def lifetime(self, since_slot: int) -> Lifetime:
        latest = await self._provider.seen(BLOCKHASH, "getLatestBlockhash", FINALIZED, since_slot=since_slot)

        return Lifetime(latest.value.blockhash, latest.value.last_valid_block_height, latest.context.slot)

    async def raised_fee(self, sender: str, to_address: str, lifetime: Lifetime) -> Fee:
        plain = b64encode(bytes(self._message(Payment(sender, to_address, 1, 0), lifetime))).decode()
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

    async def check(self, payment: Payment, lifetime: Lifetime) -> None:
        unsigned = b64encode(bytes(Transaction.new_unsigned(self._message(payment, lifetime)))).decode()
        question = {**FINALIZED, "encoding": "base64", "sigVerify": False, "minContextSlot": lifetime.slot}
        problem = (await self._provider.seen(SIMULATION, "simulateTransaction", unsigned, question, since_slot=lifetime.slot)).value.err

        if is_refusal(problem):
            message = f"A transfer of {from_lamports(payment.lamports)} SOL to {payment.to_address} would fail: {problem}"
            raise RejectedError(message)

        if problem is not None:
            message = f"The provider could not simulate the transfer: {problem}"
            raise ProviderUnavailableError(message)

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

    def _message(self, payment: Payment, lifetime: Lifetime) -> Message:
        sender = Pubkey.from_string(payment.sender)
        receiver = Pubkey.from_string(payment.to_address)
        instructions = [
            set_compute_unit_limit(self._config.compute_units),
            set_compute_unit_price(payment.unit_price),
            transfer(TransferParams(from_pubkey=sender, to_pubkey=receiver, lamports=payment.lamports)),
        ]

        return Message.new_with_blockhash(instructions, sender, Hash.from_string(lifetime.blockhash))
