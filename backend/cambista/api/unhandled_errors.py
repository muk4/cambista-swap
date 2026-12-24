from typing import TYPE_CHECKING

from cambista.domain.health import HealthCode
from cambista.services.network_context import may_pass_by_itself

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.types import ASGIApp, Receive, Scope, Send


class UnhandledErrorMiddleware:
    def __init__(self, app: ASGIApp, note: Callable[[str], Awaitable[None]]) -> None:
        self._app = app
        self._note = note

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await self._app(scope, receive, send)
        except Exception as error:
            if not may_pass_by_itself(error):
                await self._note(HealthCode.UNHANDLED_ERROR)

            raise
