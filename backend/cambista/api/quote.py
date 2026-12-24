from decimal import Decimal
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from cambista.api.errors import ErrorCode, error_responses
from cambista.api.offered import amount_shape, asset_choices
from cambista.domain.amounts import plain
from cambista.domain.fees import RateType
from cambista.domain.quote import Quote, QuoteRequest

if TYPE_CHECKING:
    from cambista.domain.offer import Offer
    from cambista.services.quotes import Quotes


class ShortageBody(BaseModel):
    asset: str
    maximum: str | None


class QuoteBody(BaseModel):
    deposit_amount: str
    payout_amount: str
    rate: str
    fee: str
    minimum: str
    maximum: str
    minimum_usd: str
    maximum_usd: str
    shortage: ShortageBody | None


def quote_router(quotes: Quotes, offer: Offer) -> APIRouter:
    router = APIRouter()
    offered = asset_choices(offer)
    shape = amount_shape(offer.amount_format)

    def body(quote: Quote) -> QuoteBody:
        shortage = quote.shortage
        shown_maximum = None if shortage is None or shortage.maximum is None else plain(shortage.maximum)

        return QuoteBody(
            deposit_amount=plain(quote.deposit_amount),
            payout_amount=plain(quote.payout_amount),
            rate=plain(quote.rate),
            fee=plain(quote.fee),
            minimum=plain(quote.limits.minimum),
            maximum=plain(quote.limits.maximum),
            minimum_usd=plain(offer.minimum_usd),
            maximum_usd=plain(quote.maximum_usd),
            shortage=None if shortage is None else ShortageBody(asset=shortage.asset, maximum=shown_maximum),
        )

    @router.get("/quote", responses=error_responses(ErrorCode.VALIDATION))
    async def get_quote(
        deposit_asset: Annotated[str, Query(json_schema_extra=offered)],
        payout_asset: Annotated[str, Query(json_schema_extra=offered)],
        rate_type: RateType,
        amount: Annotated[str | None, Query(pattern=shape)] = None,
    ) -> QuoteBody:
        given = None if amount is None else Decimal(amount)

        return body(await quotes.quote(QuoteRequest(deposit_asset, payout_asset, rate_type, given)))

    return router
