from decimal import Decimal, localcontext

from cambista.domain.amounts import EXACT

WEI_DECIMALS = 18


def to_wei(amount: Decimal) -> int:
    with localcontext(EXACT):
        wei = amount.scaleb(WEI_DECIMALS)

    if wei != wei.to_integral_value():
        message = f"{amount} ETH is not a whole number of wei"
        raise ValueError(message)

    return int(wei)


def from_wei(wei: int) -> Decimal:
    with localcontext(EXACT):
        return Decimal(wei).scaleb(-WEI_DECIMALS)
