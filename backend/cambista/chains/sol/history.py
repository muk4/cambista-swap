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
    has_failed: bool


@dataclass(frozen=True)
class Effect:
    received: int
    balance_after: int


@dataclass(frozen=True)
class Entries:
    new: list[Entry]
    newest: Entry | None


class SolanaHistory:
    def __init__(self, provider: SolanaProvider, signatures_at_once: int) -> None:
        self._provider = provider
        self._signatures_at_once = signatures_at_once

    async def between(self, address: str, after: int, through: int) -> Entries:
        found: list[Entry] = []
        page = {**FINALIZED, "minContextSlot": through, "limit": self._signatures_at_once}

        while True:
            rows = await self._provider.ask(HISTORY, "getSignaturesForAddress", address, page)
            found += [Entry(row.signature, row.slot, row.err is not None) for row in rows if row.slot <= through]

            if len(rows) < self._signatures_at_once or rows[-1].slot <= after:
                return Entries([entry for entry in reversed(found) if entry.slot > after], found[0] if found else None)

            page["before"] = rows[-1].signature

    async def effect(self, address: str, entry: Entry) -> Effect:
        question = {**FINALIZED, "encoding": "jsonParsed", "maxSupportedTransactionVersion": NEWEST_TRANSACTION_VERSION}
        transaction = await self._provider.ask(TRANSACTION, "getTransaction", entry.signature, question)

        if transaction is None:
            message = f"The provider does not have the content of {entry.signature} yet"
            raise ProviderUnavailableError(message)

        content = transaction.transaction.message
        balances = {key.pubkey: balance for key, balance in zip(content.keys, transaction.meta.balances_after, strict=False)}

        if address not in balances:
            message = f"The provider gave {entry.signature} for {address}, which is not in it"
            raise ProviderUnavailableError(message)

        transfers = [instruction.parsed.info for instruction in content.instructions if isinstance(instruction, SystemTransfer)]
        received = sum(transfer.lamports for transfer in transfers if transfer.destination == address)

        return Effect(0 if transaction.meta.err is not None else received, balances[address])
