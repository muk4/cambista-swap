from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING

from cambista.domain.amounts import EXACT

if TYPE_CHECKING:
    from cambista.domain.offer import Offer


@dataclass(frozen=True)
class Wallet:
    balance: Decimal
    paid_out_before: Decimal


@dataclass(frozen=True)
class Commitments:
    reserved: Decimal
    paid_out: Decimal
    today: Decimal


@dataclass(frozen=True)
class Funds:
    commitments: Commitments
    wallet: Wallet | None

    def available(self, offer: Offer, price_usd: Decimal) -> Decimal:
        with localcontext(EXACT):
            available = offer.daily_payout_usd / price_usd - self.commitments.today

            if self.wallet is not None:
                paid_out_since = self.commitments.paid_out - self.wallet.paid_out_before
                available = min(available, self.wallet.balance * offer.wallet_share - self.commitments.reserved - paid_out_since)

        return max(available, Decimal(0))
