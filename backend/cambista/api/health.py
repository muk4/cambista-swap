from typing import TYPE_CHECKING

from fastapi import APIRouter, status
from fastapi.responses import PlainTextResponse

if TYPE_CHECKING:
    from cambista.services.health import Health, HealthReport


def _said(report: HealthReport) -> str:
    told: list[str] = []

    if report.low_wallets:
        told.append(f"LOW: {', '.join(report.low_wallets)}")

    if report.problems:
        told.append(f"DEGRADED: {', '.join(map(str, report.problems))}")

    return "; ".join(told) or "OK"


def health_router(health: Health) -> APIRouter:
    router = APIRouter()

    @router.get("/health", response_class=PlainTextResponse, responses={status.HTTP_503_SERVICE_UNAVAILABLE: {}})
    async def get_health() -> PlainTextResponse:
        report = await health.report()

        if not report.is_database_up:
            return PlainTextResponse("DOWN", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

        return PlainTextResponse(_said(report))

    return router
