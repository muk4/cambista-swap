from typing import cast

REFUSALS = {
    "AccountNotFound",
    "InsufficientFundsForFee",
    "InsufficientFundsForRent",
    "InstructionError",
    "InvalidAccountForFee",
    "InvalidWritableAccount",
    "ProgramAccountNotFound",
}


def is_refusal(problem: object) -> bool:
    names = cast("dict[str, object]", problem) if isinstance(problem, dict) else {str(problem)}

    return bool(REFUSALS & set(names))
