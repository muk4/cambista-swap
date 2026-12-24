from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from cambista.api.errors import ErrorCode, error_responses
from cambista.domain.amounts import plain
from cambista.domain.fees import RateType

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue

    from cambista.services.examples import ExampleOffer, Examples
    from cambista.services.swaps import SwapView


def examples_router[SwapBody: BaseModel](
    examples: Examples, offered: dict[str, JsonValue], swap_body: type[SwapBody], as_body: Callable[[SwapView], SwapBody], max_body_bytes: int
) -> APIRouter:
    router = APIRouter()

    class ExampleBody(BaseModel):
        deposit_asset: Annotated[str, Field(json_schema_extra=offered)]
        payout_asset: Annotated[str, Field(json_schema_extra=offered)]
        deposit_amount: str
        payout_amount: str
        usd: str
        payout_address: str
        refund_address: str
        shortage: bool
        down_network: str | None

    class NewExampleBody(BaseModel):
        rate_type: RateType
        turnstile_token: str = ""

    def body(example: ExampleOffer) -> ExampleBody:
        quote = example.quote

        return ExampleBody(
            deposit_asset=example.deposit_asset,
            payout_asset=example.payout_asset,
            deposit_amount=plain(quote.deposit_amount),
            payout_amount=plain(quote.payout_amount),
            usd=plain(example.usd),
            payout_address=example.payout_address,
            refund_address=example.refund_address,
            shortage=quote.shortage is not None,
            down_network=quote.down_network,
        )

    @router.get("/swaps/example")
    async def get_example(rate_type: RateType) -> ExampleBody:
        return body(await examples.offer(rate_type))

    @router.post(
        "/swaps/example",
        status_code=status.HTTP_201_CREATED,
        response_model=swap_body,
        responses=error_responses(
            ErrorCode.VALIDATION,
            ErrorCode.BOT_CHECK,
            ErrorCode.PROVIDER_DOWN,
            ErrorCode.NO_LIQUIDITY,
            ErrorCode.SWAP_LIMIT,
            ErrorCode.EXAMPLE_LIMIT,
        ),
        max_body_size=max_body_bytes,
    )
    async def post_example(new: NewExampleBody) -> BaseModel:
        return as_body(await examples.create(new.rate_type, new.turnstile_token))

    return router
