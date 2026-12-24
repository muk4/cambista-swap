from typing import TYPE_CHECKING

from cambista.chains.base import TRY_LATER_CODES

if TYPE_CHECKING:
    from collections.abc import Collection

EXECUTION_REVERTED = 3
ALREADY_KNOWN = ("already known", "alreadyknown", "already imported")
NONCE_USED = ("nonce too low", "oldnonce")
FAILED_EXECUTION = (
    "execution reverted",
    "gas required exceeds allowance",
    "out of gas",
    "evm error",
    "invalid opcode",
    "invalid jump",
    "stack underflow",
    "stack limit reached",
    "gas uint64 overflow",
    "return data out of bounds",
    "out of memory",
)
REFUSED_TRANSACTION = ("insufficient funds", "underpriced", "intrinsic gas too low", "exceeds block gas limit", "invalid sender", "invalid chain id")
REFUSALS = (*ALREADY_KNOWN, *NONCE_USED, *FAILED_EXECUTION, *REFUSED_TRANSACTION)


def says(reason: str, phrases: Collection[str]) -> bool:
    return any(phrase in reason.lower() for phrase in phrases)


def is_refusal(code: object, reason: str) -> bool:
    return code not in TRY_LATER_CODES and (code == EXECUTION_REVERTED or says(reason, REFUSALS))
