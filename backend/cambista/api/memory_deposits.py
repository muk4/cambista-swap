from decimal import Decimal
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from cambista.api.offered import amount_shape
from cambista.domain.refusal import InvalidInputError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cambista.domain.amounts import AmountFormat


def memory_deposits_router(payers: Mapping[str, Callable[[str, Decimal], object]], digits: AmountFormat, max_body_bytes: int) -> APIRouter:
    router = APIRouter(include_in_schema=False)

    class MemoryDepositBody(BaseModel):
        asset: str
        address: str
        amount: Annotated[str, Field(pattern=amount_shape(digits))]

    @router.post("/memory/deposits", status_code=status.HTTP_204_NO_CONTENT, max_body_size=max_body_bytes)
    async def post_deposit(deposit: MemoryDepositBody) -> None:
        pay = payers.get(deposit.asset)

        if pay is None:
            raise InvalidInputError(fields=("asset",))

        pay(deposit.address, Decimal(deposit.amount))

    return router
