import secrets
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, override

from lagging_solana import MempoolProvider, Snapshot
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from solana_control import FINALIZED, SolanaControl
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM_PROGRAM
from solders.system_program import CreateAccountParams, TransferParams, create_account, transfer

from cambista.chains.base import TEST_WALLET_INDEX
from cambista.chains.sol.keys import SolanaKeys
from cambista.chains.sol.lamports import from_lamports, to_lamports
from cambista.chains.sol.network import SolanaNetwork
from cambista.chains.sol_address import is_sol_address
from cambista.config import MEMORY_WALLET_FUNDS, SOLANA, SolanaConfig

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping
    from decimal import Decimal
    from typing import Any

    from solders.instruction import Instruction
    from solders.transaction import Transaction

    from cambista.chains.base import SignedTx, Transfer, TxState

SHIFTS = 1_000_000
INDEXES_FOR_ONE_TEST = 1000
SIGNATURE_FEE = 5000
RESERVED_ADDRESS = "SysvarC1ock11111111111111111111111111111111"


class ShiftedKeys(SolanaKeys):
    def __init__(self, name: str, words: str, shift: int) -> None:
        super().__init__(name, words)
        self._shift = shift

    @override
    def keypair(self, index: int) -> Keypair:
        return super().keypair(self._shift + index)


class LocalSolana(SolanaNetwork):
    def __init__(self, url: str, settings: SolanaConfig = SOLANA) -> None:
        self.shift = secrets.randbelow(SHIFTS) * INDEXES_FOR_ONE_TEST
        self.payout_keys = ShiftedKeys("PAYOUT_SEED", PAYOUT_SEED, self.shift)
        self.deposit_keys = ShiftedKeys("DEPOSIT_SEED", DEPOSIT_SEED, self.shift)
        self.control = SolanaControl(url)
        self.settings = replace(settings, genesis_hash=self.control.ask("getGenesisHash"))
        self.provider = MempoolProvider(url, settings.call_seconds)
        super().__init__(self.provider, self.payout_keys, self.deposit_keys, is_sol_address, self.settings)
        self.somebody = Keypair()
        self.forced_states: dict[str, TxState] = {}
        self.refused_addresses: set[str] = set()
        self.smallest_account = self.control.ask("getMinimumBalanceForRentExemption", 0)
        self._start_slot = self.control.ask("getSlot", FINALIZED)

    @property
    def funds(self) -> Decimal:
        return from_lamports(self.control.balance(self.payout_address()))

    @funds.setter
    def funds(self, funds: Decimal) -> None:
        self._set_balance(self.payout_keys.keypair(0), funds)

    @property
    def test_funds(self) -> Decimal:
        return from_lamports(self.control.balance(self.deposit_address(TEST_WALLET_INDEX)))

    @test_funds.setter
    def test_funds(self, funds: Decimal) -> None:
        self._set_balance(self.deposit_keys.keypair(TEST_WALLET_INDEX), funds)

    def _set_balance(self, wallet: Keypair, funds: Decimal) -> None:
        address = str(wallet.pubkey())
        missing = to_lamports(funds) - self.control.balance(address)

        if missing > 0:
            self.control.wait_for([self.control.airdrop(address, missing)])
        elif missing < 0:
            away = TransferParams(from_pubkey=wallet.pubkey(), to_pubkey=self.somebody.pubkey(), lamports=-missing)
            self.control.send(bytes(self.control.sign([transfer(away)], [self.somebody, wallet])))

    @property
    def fee(self) -> Decimal:
        return from_lamports(int(SIGNATURE_FEE * self.settings.fee_multiplier))

    @fee.setter
    def fee(self, fee: Decimal) -> None:
        message = f"The validator sets its fee itself, so it cannot be {fee}"
        raise NotImplementedError(message)

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        if transfer.to_address in self.refused_addresses:
            transfer = replace(transfer, to_address=RESERVED_ADDRESS)

        return await super().sign(transfer)

    @override
    async def _known_state(self, signature: str) -> TxState:
        return self.forced_states.get(signature) or await super()._known_state(signature)

    def fund_somebody(self) -> None:
        self.funds = MEMORY_WALLET_FUNDS
        self.test_funds = MEMORY_WALLET_FUNDS
        self.control.wait_for([self.control.airdrop(str(self.somebody.pubkey()), to_lamports(MEMORY_WALLET_FUNDS))])

    def pay(self, address: str, amount: Decimal) -> str:
        receiver, lamports = Pubkey.from_string(address), to_lamports(amount)
        payment = transfer(TransferParams(from_pubkey=self.somebody.pubkey(), to_pubkey=receiver, lamports=lamports))
        is_too_small = self.control.balance(address) + lamports < self.smallest_account
        signed = self._opened_with(address, payment) if is_too_small else self.control.sign([payment], [self.somebody])
        signature = str(signed.signatures[0])
        self.provider.waiting[signature] = bytes(signed)

        return signature

    def _opened_with(self, address: str, payment: Instruction) -> Transaction:
        owner = next(key for index in range(INDEXES_FOR_ONE_TEST) if str((key := self.deposit_keys.keypair(index)).pubkey()) == address)
        opening = CreateAccountParams(
            from_pubkey=self.somebody.pubkey(), to_pubkey=owner.pubkey(), lamports=self.smallest_account, space=0, owner=SYSTEM_PROGRAM
        )

        return self.control.sign([create_account(opening), payment], [self.somebody, owner])

    def mine(self, blocks: int = 1) -> None:
        if blocks > 0:
            waiting = [*self.provider.waiting.values()]
            self.provider.waiting.clear()
            self.control.send(*waiting)

    def forget(self, tx_hash: str) -> None:
        self.provider.waiting.pop(tx_hash, None)

    def bring_back(self, tx_hash: str) -> None:
        message = f"A deposit is found when it is finalized, so {tx_hash} cannot vanish and come back"
        raise NotImplementedError(message)

    def fall_behind(self) -> None:
        latest = self.control.ask("getLatestBlockhash", FINALIZED)
        epoch = self.control.ask("getEpochInfo", {**FINALIZED, "minContextSlot": latest["context"]["slot"]})
        slot = epoch["absoluteSlot"]
        self.provider.outdated = Snapshot(slot, {"getLatestBlockhash": latest, "getEpochInfo": epoch, "getSlot": slot})

    def catch_up(self) -> None:
        self.provider.outdated = None

    def held(self, address: str) -> Decimal:
        return from_lamports(self.control.balance(address))

    def received(self, address: str) -> dict[str, Decimal]:
        rows = self.control.ask("getSignaturesForAddress", address, FINALIZED)
        contents = {row["signature"]: self.control.transaction(row["signature"]) for row in reversed(rows) if row["slot"] >= self._start_slot}
        ours = {self.payout_address(), str(self.somebody.pubkey()), *(self.deposit_address(index) for index in range(10))}
        amounts = {signature: self._transferred(content, address, ours) for signature, content in contents.items()}

        return {signature: from_lamports(lamports) for signature, lamports in amounts.items() if lamports > 0}

    def _transferred(self, content: Mapping[str, Any], address: str, senders: set[str]) -> int:
        transfers = [
            instruction["parsed"]["info"]
            for instruction in content["transaction"]["message"]["instructions"]
            if instruction.get("program") == "system" and instruction["parsed"]["type"] == "transfer" and content["meta"]["err"] is None
        ]

        return sum(sent["lamports"] for sent in transfers if sent["destination"] == address and sent["source"] in senders)


@asynccontextmanager
async def local_solana(url: str, settings: SolanaConfig = SOLANA) -> AsyncGenerator[LocalSolana]:
    network = LocalSolana(url, settings)
    network.fund_somebody()

    try:
        yield network
    finally:
        await network.close()
        network.control.close()
