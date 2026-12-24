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
TEMPORARY = {
    "AccountInUse",
    "BlockhashNotFound",
    "ClusterMaintenance",
    "WouldExceedAccountDataBlockLimit",
    "WouldExceedMaxAccountCostLimit",
    "WouldExceedMaxBlockCostLimit",
}


def _names(problem: object) -> set[str]:
    return set(cast("dict[str, object]", problem)) if isinstance(problem, dict) else {str(problem)}


def is_refusal(problem: object) -> bool:
    return bool(REFUSALS & _names(problem))


def is_temporary(problem: object) -> bool:
    return bool(TEMPORARY & _names(problem))
