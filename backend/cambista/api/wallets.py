from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field

from cambista.api.errors import ErrorCode, error_responses
from cambista.api.offered import asset_choices
from cambista.domain.amounts import plain, plain_or_none

if TYPE_CHECKING:
    from cambista.domain.offer import Offer
    from cambista.services.wallet_states import WalletState, WalletStates


def wallets_router(states: WalletStates, offer: Offer) -> APIRouter:
    router = APIRouter()
    offered = asset_choices(offer)

    class WalletBody(BaseModel):
        asset: Annotated[str, Field(json_schema_extra=offered)]
        is_test: bool
        address: str
        balance: str
        value_usd: str
        free: str | None
        is_low: bool

    def body(state: WalletState) -> WalletBody:
        return WalletBody(
            asset=state.wallet.asset,
            is_test=state.wallet.is_test,
            address=state.address,
            balance=plain(state.balance),
            value_usd=plain(state.value_usd),
            free=plain_or_none(state.free),
            is_low=state.is_low,
        )

    @router.get("/wallets", responses=error_responses(ErrorCode.PROVIDER_DOWN))
    async def get_wallets() -> list[WalletBody]:
        return [body(state) for state in await states.read()]

    return router
