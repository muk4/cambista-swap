from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from cambista.api.errors import ErrorCode, error_responses
from cambista.api.examples import examples_router
from cambista.api.offered import amount_shape, asset_choices
from cambista.domain.amounts import plain, plain_or_none
from cambista.domain.events import EventType
from cambista.domain.fees import RateType
from cambista.domain.quote import QuoteRequest
from cambista.domain.swap import SwapReason, SwapRequest, SwapStatus

if TYPE_CHECKING:
    from cambista.domain.offer import Offer
    from cambista.services.examples import Examples
    from cambista.services.swaps import Swaps, SwapView

LARGEST_EVENT_ID = 2**63 - 1


class EventBody(BaseModel):
    id: int
    type: EventType
    data: dict[str, str]
    created_at: datetime


class ConfirmationsBody(BaseModel):
    count: int
    required: int


class RefundBody(BaseModel):
    received_amount: str
    sent_amount: str | None


def swaps_router(swaps: Swaps, examples: Examples, offer: Offer, contact_email: str, max_body_bytes: int) -> APIRouter:
    router = APIRouter()
    offered = asset_choices(offer)

    class NewSwapBody(BaseModel):
        deposit_asset: Annotated[str, Field(json_schema_extra=offered)]
        payout_asset: Annotated[str, Field(json_schema_extra=offered)]
        rate_type: RateType
        amount: Annotated[str, Field(pattern=amount_shape(offer.amount_format))]
        payout_address: str
        refund_address: str
        turnstile_token: str = ""

    class SwapBody(BaseModel):
        id: str
        status: SwapStatus
        reason: SwapReason | None
        deposit_asset: Annotated[str, Field(json_schema_extra=offered)]
        payout_asset: Annotated[str, Field(json_schema_extra=offered)]
        rate_type: RateType
        deposit_amount: str
        payout_amount: str
        received_amount: str | None
        deposit_address: str
        payout_address: str
        seconds_left: int
        refund_until: datetime | None
        refund: RefundBody | None
        confirmations: ConfirmationsBody | None
        leaves_further_deposits: bool
        contact_email: str | None
        payment_tx_hash: str | None
        is_example: bool

    def body(view: SwapView) -> SwapBody:
        swap = view.swap
        refund = view.refund
        confirmations = view.confirmations

        return SwapBody(
            id=str(swap.id),
            status=swap.status,
            reason=swap.reason,
            deposit_asset=swap.deposit_asset,
            payout_asset=swap.payout_asset,
            rate_type=swap.rate_type,
            deposit_amount=plain(swap.deposit_amount),
            payout_amount=plain(view.payout_amount),
            received_amount=plain_or_none(view.received_amount),
            deposit_address=swap.deposit_address,
            payout_address=swap.payout_address,
            seconds_left=view.seconds_left,
            refund_until=view.refund_until,
            refund=None
            if refund is None
            else RefundBody(received_amount=plain(refund.received_amount), sent_amount=plain_or_none(refund.sent_amount)),
            confirmations=None if confirmations is None else ConfirmationsBody(count=confirmations.count, required=confirmations.required),
            leaves_further_deposits=swap.leaves_further_deposits,
            contact_email=contact_email or None if swap.leaves_further_deposits else None,
            payment_tx_hash=view.payment_tx_hash,
            is_example=swap.is_example,
        )

    @router.post(
        "/swaps",
        status_code=status.HTTP_201_CREATED,
        responses=error_responses(ErrorCode.VALIDATION, ErrorCode.BOT_CHECK, ErrorCode.PROVIDER_DOWN, ErrorCode.NO_LIQUIDITY, ErrorCode.SWAP_LIMIT),
        max_body_size=max_body_bytes,
    )
    async def post_swap(new: NewSwapBody) -> SwapBody:
        quote = QuoteRequest(new.deposit_asset, new.payout_asset, new.rate_type, Decimal(new.amount))

        return body(await swaps.create(SwapRequest(quote, new.payout_address, new.refund_address), new.turnstile_token))

    router.include_router(examples_router(examples, offered, SwapBody, body, max_body_bytes))

    @router.get("/swaps/{guid}", responses=error_responses(ErrorCode.NOT_FOUND))
    async def get_swap(guid: str) -> SwapBody:
        return body(await swaps.read(guid))

    @router.get("/swaps/{guid}/events", responses=error_responses(ErrorCode.NOT_FOUND, ErrorCode.VALIDATION))
    async def get_events(guid: str, after: Annotated[int, Query(ge=0, le=LARGEST_EVENT_ID)] = 0) -> list[EventBody]:
        return [
            EventBody(id=event.id, type=event.type, data=dict(event.data), created_at=event.created_at) for event in await swaps.events(guid, after)
        ]

    return router
