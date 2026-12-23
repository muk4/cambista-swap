from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import TYPE_CHECKING

from cambista.domain.amounts import plain, round_down, to_significant_digits
from cambista.domain.fees import RateType, exact_rate, payout_at_rate
from cambista.domain.limits import Limits, swap_limits
from cambista.domain.refusal import InvalidInputError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cambista.domain.assets import Asset
    from cambista.domain.offer import Offer


@dataclass(frozen=True)
class QuoteRequest:
    deposit_asset: str
    payout_asset: str
    rate_type: RateType
    amount: Decimal | None


@dataclass(frozen=True)
class Quote:
    deposit_amount: Decimal
    payout_amount: Decimal
    rate: Decimal
    exact_rate: Decimal
    fee: Decimal
    limits: Limits


def _pair(offer: Offer, request: QuoteRequest) -> tuple[Asset, Asset]:
    deposit = offer.find(request.deposit_asset)
    payout = offer.find(request.payout_asset)

    if deposit is None:
        raise InvalidInputError(fields=("deposit_asset",))

    if payout is None or payout == deposit:
        raise InvalidInputError(fields=("payout_asset",))

    return deposit, payout


def make_quote(offer: Offer, prices_usd: Mapping[str, Decimal], request: QuoteRequest) -> Quote:
    deposit, payout = _pair(offer, request)
    deposit_price = prices_usd[deposit.code]
    payout_price = prices_usd[payout.code]
    limits = swap_limits(deposit_price, offer.minimum_usd, offer.maximum_usd, decimals=deposit.decimals, digits=offer.limit_digits)

    if request.amount is None:
        amount = to_significant_digits(offer.start_usd / deposit_price, offer.start_digits, deposit.decimals, ROUND_HALF_EVEN)
    else:
        amount = round_down(request.amount, deposit.decimals)

    if not limits.allows(amount):
        params = {
            "minimum": plain(limits.minimum),
            "maximum": plain(limits.maximum),
            "minimum_usd": plain(offer.minimum_usd),
            "maximum_usd": plain(offer.maximum_usd),
        }
        raise InvalidInputError(fields=("amount",), params=params)

    fee = offer.fees[request.rate_type]
    rate = exact_rate(deposit_price, payout_price)

    return Quote(
        deposit_amount=amount,
        payout_amount=payout_at_rate(amount, rate, fee, payout.decimals),
        rate=round_down(rate, payout.decimals),
        exact_rate=rate,
        fee=fee,
        limits=limits,
    )
