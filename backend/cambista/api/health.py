from typing import TYPE_CHECKING

from fastapi import APIRouter, status
from fastapi.responses import PlainTextResponse

if TYPE_CHECKING:
    from cambista.services.health import Health


def health_router(health: Health) -> APIRouter:
    router = APIRouter()

    @router.get("/health", response_class=PlainTextResponse, responses={status.HTTP_503_SERVICE_UNAVAILABLE: {}})
    async def get_health() -> PlainTextResponse:
        report = await health.report()

        if not report.is_database_up:
            return PlainTextResponse("DOWN", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

        if report.stuck_networks:
            return PlainTextResponse(f"DEGRADED: {', '.join(f'QUEUE_STUCK {network}' for network in report.stuck_networks)}")

        return PlainTextResponse("OK")

    return router
