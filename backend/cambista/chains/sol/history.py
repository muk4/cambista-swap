from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import ProviderUnavailableError
from cambista.chains.sol.answers import HISTORY, TRANSACTION, SystemTransfer
from cambista.chains.sol.provider import FINALIZED

if TYPE_CHECKING:
    from cambista.chains.sol.provider import SolanaProvider

NEWEST_TRANSACTION_VERSION = 1


@dataclass(frozen=True)
class Entry:
    signature: str
    slot: int
    has_failed: bool = False


@dataclass(frozen=True)
class Effect:
    received: int
    balance_after: int


@dataclass(frozen=True)
class Page:
    entries: list[Entry]
    is_last: bool


class SolanaHistory:
    def __init__(self, provider: SolanaProvider, signatures_at_once: int) -> None:
        self._provider = provider
        self._signatures_at_once = signatures_at_once
        self._searched_down_to: dict[str, str] = {}

    async def page(self, address: str, since_slot: int, before: str | None = None) -> Page:
        question: dict[str, object] = {**FINALIZED, "minContextSlot": since_slot, "limit": self._signatures_at_once}

        if before is not None:
            question["before"] = before

        rows = await self._provider.ask(HISTORY, "getSignaturesForAddress", address, question)

        return Page([Entry(row.signature, row.slot, row.err is not None) for row in rows], len(rows) < self._signatures_at_once)

    async def holds(self, address: str, sought: Entry, since_slot: int) -> bool:
        while True:
            page = await self.page(address, since_slot, self._searched_down_to.get(sought.signature))
            is_there = any(entry.signature == sought.signature for entry in page.entries)

            if is_there or page.is_last or page.entries[-1].slot <= sought.slot:
                self._searched_down_to.pop(sought.signature, None)

                return is_there

            self._searched_down_to[sought.signature] = page.entries[-1].signature

    async def effect(self, address: str, signature: str) -> Effect:
        question = {**FINALIZED, "encoding": "jsonParsed", "maxSupportedTransactionVersion": NEWEST_TRANSACTION_VERSION}
        transaction = await self._provider.ask(TRANSACTION, "getTransaction", signature, question)

        if transaction is None:
            message = f"The provider does not have the content of {signature} yet"
            raise ProviderUnavailableError(message)

        content = transaction.transaction.message
        balances = {key.pubkey: balance for key, balance in zip(content.keys, transaction.meta.balances_after, strict=False)}

        if address not in balances:
            message = f"The provider gave {signature} for {address}, which is not in it"
            raise ProviderUnavailableError(message)

        transfers = [instruction.parsed.info for instruction in content.instructions if isinstance(instruction, SystemTransfer)]
        received = sum(transfer.lamports for transfer in transfers if transfer.destination == address)

        return Effect(0 if transaction.meta.err is not None else received, balances[address])
