from typing import TYPE_CHECKING

from fastapi import APIRouter, status
from fastapi.responses import PlainTextResponse

if TYPE_CHECKING:
    from cambista.services.health import Health


def health_router(health: Health) -> APIRouter:
    router = APIRouter()

    @router.get("/health", response_class=PlainTextResponse, responses={status.HTTP_503_SERVICE_UNAVAILABLE: {}})
    async def get_health() -> PlainTextResponse:
        if await health.is_database_up():
            return PlainTextResponse("OK")

        return PlainTextResponse("DOWN", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    return router
