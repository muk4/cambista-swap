from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection

ALREADY_THERE = (
    "already in mempool",
    "txn-already-in-mempool",
    "txn-already-known",
    "txn-same-nonwitness-data-in-mempool",
    "already in block chain",
    "already in utxo set",
)
SPENT_OR_UNKNOWN_COINS = ("missingorspent", "missing-inputs", "missing inputs")
REFUSED_TRANSACTION = (
    "txn-mempool-conflict",
    "insufficient fee",
    "min relay fee not met",
    "mempool min fee not met",
    "replacement",
    "too-long-mempool-chain",
    "too-many-",
    "dust",
    "bad-txns",
    "bad-witness",
    "non-mandatory-script-verify-flag",
    "mandatory-script-verify-flag",
    "mempool-script-verify-flag",
    "max-fee-exceeded",
    "fee exceeds maximum",
    "tx-size",
    "scriptpubkey",
    "version",
    "non-final",
    "non-bip68-final",
    "tx decode failed",
)


def says(reason: str, phrases: Collection[str]) -> bool:
    return any(phrase in reason.lower() for phrase in phrases)


def may_have_gone_through(reason: str) -> bool:
    return says(reason, (*ALREADY_THERE, *SPENT_OR_UNKNOWN_COINS))


def is_refusal(reason: str) -> bool:
    return says(reason, REFUSED_TRANSACTION)
