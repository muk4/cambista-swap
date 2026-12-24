from dataclasses import dataclass, replace
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from typing import TYPE_CHECKING

from cambista.domain.amounts import plain, round_down, to_significant_digits
from cambista.domain.fees import RateType, deposit_for, exact_rate, payout_at_rate
from cambista.domain.limits import Limits, swap_limits
from cambista.domain.refusal import InvalidInputError

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from cambista.domain.assets import Asset
    from cambista.domain.funds import Funds
    from cambista.domain.offer import Offer

USD_DECIMALS = 2


@dataclass(frozen=True)
class QuoteRequest:
    deposit_asset: str
    payout_asset: str
    rate_type: RateType
    amount: Decimal | None

    @property
    def pair(self) -> tuple[str, str]:
        return self.deposit_asset, self.payout_asset

    def first_of(self, assets: Collection[str]) -> str | None:
        return next((asset for asset in self.pair if asset in assets), None)


@dataclass(frozen=True)
class Shortage:
    asset: str
    maximum: Decimal | None


@dataclass(frozen=True)
class Quote:
    deposit_amount: Decimal
    payout_amount: Decimal
    rate: Decimal
    exact_rate: Decimal
    fee: Decimal
    limits: Limits
    maximum_usd: Decimal
    shortage: Shortage | None
    down_network: str | None = None


@dataclass(frozen=True)
class _Trade:
    deposit: Asset
    payout: Asset
    deposit_price: Decimal
    payout_price: Decimal
    rate: Decimal
    fee: Decimal


def _pair(offer: Offer, request: QuoteRequest) -> tuple[Asset, Asset]:
    deposit = offer.find(request.deposit_asset)
    payout = offer.find(request.payout_asset)

    if deposit is None:
        raise InvalidInputError(fields=("deposit_asset",))

    if payout is None or payout == deposit:
        raise InvalidInputError(fields=("payout_asset",))

    return deposit, payout


def _trade(offer: Offer, prices_usd: Mapping[str, Decimal], request: QuoteRequest) -> _Trade:
    deposit, payout = _pair(offer, request)
    deposit_price = prices_usd[deposit.code]
    payout_price = prices_usd[payout.code]

    return _Trade(deposit, payout, deposit_price, payout_price, exact_rate(deposit_price, payout_price), offer.fees[request.rate_type])


def _affordable(offer: Offer, trade: _Trade, funds: Funds) -> Decimal:
    deposit = deposit_for(funds.available(offer, trade.payout_price), trade.rate, trade.fee)

    return to_significant_digits(deposit, offer.limit_digits, trade.deposit.decimals, ROUND_FLOOR)


def _first_amount(offer: Offer, trade: _Trade, limits: Limits) -> Decimal:
    decimals = trade.deposit.decimals
    usual = to_significant_digits(offer.start_usd / trade.deposit_price, offer.start_digits, decimals, ROUND_HALF_EVEN)

    if limits.maximum < limits.minimum or usual <= limits.maximum:
        return usual

    return max(limits.minimum, to_significant_digits(limits.maximum, offer.start_digits, decimals, ROUND_FLOOR))


def _shortage(trade: _Trade, limits: Limits, amount: Decimal) -> Shortage | None:
    if limits.maximum < limits.minimum:
        return Shortage(trade.payout.code, None)

    return Shortage(trade.payout.code, limits.maximum) if amount > limits.maximum else None


def make_quote(offer: Offer, prices_usd: Mapping[str, Decimal], request: QuoteRequest, funds: Funds | None = None) -> Quote:
    trade = _trade(offer, prices_usd, request)
    limits = swap_limits(trade.deposit_price, offer.minimum_usd, offer.maximum_usd, decimals=trade.deposit.decimals, digits=offer.limit_digits)
    lowered, maximum_usd = limits, offer.maximum_usd

    if funds is not None and (affordable := _affordable(offer, trade, funds)) < limits.maximum:
        lowered = replace(limits, maximum=affordable)
        maximum_usd = round_down(affordable * trade.deposit_price, USD_DECIMALS)

    is_out = lowered.maximum < lowered.minimum
    amount = _first_amount(offer, trade, lowered) if request.amount is None else round_down(request.amount, trade.deposit.decimals)

    if not is_out and not limits.allows(amount):
        params = {
            "minimum": plain(lowered.minimum),
            "maximum": plain(lowered.maximum),
            "minimum_usd": plain(offer.minimum_usd),
            "maximum_usd": plain(maximum_usd),
        }
        raise InvalidInputError(fields=("amount",), params=params)

    return Quote(
        deposit_amount=amount,
        payout_amount=payout_at_rate(amount, trade.rate, trade.fee, trade.payout.decimals),
        rate=round_down(trade.rate, trade.payout.decimals),
        exact_rate=trade.rate,
        fee=trade.fee,
        limits=lowered,
        maximum_usd=maximum_usd,
        shortage=_shortage(trade, lowered, amount),
    )
