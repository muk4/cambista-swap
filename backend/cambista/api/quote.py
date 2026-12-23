from decimal import Decimal
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, JsonValue

from cambista.api.errors import ErrorBody
from cambista.domain.amounts import plain
from cambista.domain.fees import RateType
from cambista.domain.quote import Quote, QuoteRequest

if TYPE_CHECKING:
    from cambista.domain.offer import Offer
    from cambista.services.quotes import Quotes


class QuoteBody(BaseModel):
    deposit_amount: str
    payout_amount: str
    rate: str
    fee: str
    minimum: str
    maximum: str
    minimum_usd: str
    maximum_usd: str


def quote_router(quotes: Quotes, offer: Offer) -> APIRouter:
    router = APIRouter()
    offered: dict[str, JsonValue] = {"enum": [asset.code for asset in offer.assets]}
    digits = offer.amount_format
    shape = rf"^[0-9]{{1,{digits.whole_digits}}}(\.[0-9]{{1,{digits.fraction_digits}}})?$"

    def body(quote: Quote) -> QuoteBody:
        return QuoteBody(
            deposit_amount=plain(quote.deposit_amount),
            payout_amount=plain(quote.payout_amount),
            rate=plain(quote.rate),
            fee=plain(quote.fee),
            minimum=plain(quote.limits.minimum),
            maximum=plain(quote.limits.maximum),
            minimum_usd=plain(offer.minimum_usd),
            maximum_usd=plain(offer.maximum_usd),
        )

    @router.get("/quote", responses={status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorBody}})
    async def get_quote(
        deposit_asset: Annotated[str, Query(json_schema_extra=offered)],
        payout_asset: Annotated[str, Query(json_schema_extra=offered)],
        rate_type: RateType,
        amount: Annotated[str | None, Query(pattern=shape)] = None,
    ) -> QuoteBody:
        given = None if amount is None else Decimal(amount)

        return body(await quotes.quote(QuoteRequest(deposit_asset, payout_asset, rate_type, given)))

    return router
