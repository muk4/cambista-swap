from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING

from cambista.domain.amounts import EXACT

if TYPE_CHECKING:
    from datetime import datetime

    from cambista.domain.offer import Offer


@dataclass(frozen=True)
class Wallet:
    balance: Decimal
    settled_before: datetime


@dataclass(frozen=True)
class Commitments:
    reserved: Decimal
    settling: Decimal
    today: Decimal


@dataclass(frozen=True)
class Funds:
    commitments: Commitments
    wallet: Wallet | None

    def available(self, offer: Offer, price_usd: Decimal) -> Decimal:
        with localcontext(EXACT):
            available = offer.daily_payout_usd / price_usd - self.commitments.today

        if self.wallet is not None:
            available = min(available, free_funds(offer, self.commitments, self.wallet))

        return max(available, Decimal(0))


def free_funds(offer: Offer, commitments: Commitments, wallet: Wallet) -> Decimal:
    with localcontext(EXACT):
        free = wallet.balance * offer.wallet_share - commitments.reserved - commitments.settling

    return max(free, Decimal(0))
