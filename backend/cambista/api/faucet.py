from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field

from cambista.api.errors import ErrorCode, error_responses
from cambista.api.offered import asset_choices
from cambista.domain.amounts import plain
from cambista.domain.faucet import Claim

if TYPE_CHECKING:
    from cambista.api.client_address import ClientAddress
    from cambista.domain.offer import Offer
    from cambista.services.faucet import Faucet


class FaucetBody(BaseModel):
    amounts: dict[str, str]


def faucet_router(faucet: Faucet, offer: Offer, client_address: ClientAddress, max_body_bytes: int) -> APIRouter:
    router = APIRouter()
    offered = asset_choices(offer)

    class NewClaimBody(BaseModel):
        asset: Annotated[str, Field(json_schema_extra=offered)]
        address: str
        turnstile_token: str = ""

    class GrantBody(BaseModel):
        asset: Annotated[str, Field(json_schema_extra=offered)]
        amount: str
        tx_hash: str | None

    @router.get("/faucet")
    async def get_faucet() -> FaucetBody:
        return FaucetBody(amounts={asset: plain(amount) for asset, amount in (await faucet.amounts()).items()})

    @router.post(
        "/faucet",
        status_code=status.HTTP_201_CREATED,
        responses=error_responses(ErrorCode.VALIDATION, ErrorCode.BOT_CHECK, ErrorCode.PROVIDER_DOWN, ErrorCode.FAUCET_LIMIT, ErrorCode.FAUCET_EMPTY),
        max_body_size=max_body_bytes,
    )
    async def post_faucet(new: NewClaimBody, request: Request) -> GrantBody:
        claim = Claim(new.asset, new.address, client_address.of(request.scope))
        grant = await faucet.claim(claim, new.turnstile_token)

        return GrantBody(asset=grant.asset, amount=plain(grant.amount), tx_hash=grant.tx_hash)

    return router
