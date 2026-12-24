from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from stage import Copy, Stage

CONFIRMING = ["main"]
PAYING_OUT = [*CONFIRMING, "mine", "ETH deposits"]
PAYOUT_SENT = [*PAYING_OUT, "SOL payments"]
REFUND_QUEUED = ["wrong", "mine", "ETH deposits"]
SECOND_REFUND_QUEUED = ["second", "mine", "ETH deposits"]


async def advance_to(stage: Stage, copy: Copy, swap: dict[str, str], steps: list[str]) -> None:
    for step in steps:
        match step:
            case "main":
                stage.deposit(swap)
                await copy.find_deposits()
            case "wrong":
                stage.deposit(swap, "0.5")
                await copy.find_deposits()
            case "second":
                stage.deposit(swap, "0.3")
                await copy.find_deposits()
            case "mine":
                stage.networks["ETH"].mine(6)
            case "ETH deposits":
                await copy.find_deposits()
            case "ETH payments":
                await copy.pay_out("ETH")
            case "SOL payments":
                await copy.pay_out("SOL")
            case _:
                await stage.finish(copy)


async def swap_at(stage: Stage, copy: Copy, steps: list[str]) -> dict[str, str]:
    swap = await stage.create()
    await advance_to(stage, copy, swap, steps)

    return swap


async def finished(stage: Stage, copy: Copy, end: str = "completed") -> dict[str, str]:
    swap = await swap_at(stage, copy, ["main" if end == "completed" else "wrong", "end"])
    assert await stage.status(swap) == end

    return swap
