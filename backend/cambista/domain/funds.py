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
                free = self.wallet.balance * offer.wallet_share - self.commitments.reserved - self.commitments.settling
                available = min(available, free)

        return max(available, Decimal(0))
