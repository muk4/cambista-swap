from collections import OrderedDict, deque
from typing import TYPE_CHECKING

from cambista.api.errors import ErrorCode, refusal_response

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from starlette.types import ASGIApp, Receive, Scope, Send

    from cambista.api.client_address import ClientAddress


class RequestLimit:
    def __init__(self, *, limit: int, window_seconds: float, max_addresses: int, clock: Callable[[], datetime]) -> None:
        self._limit = limit
        self._window_seconds = window_seconds
        self._max_addresses = max_addresses
        self._clock = clock
        self._admitted: OrderedDict[str, deque[float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._admitted)

    def admits(self, address: str) -> bool:
        times = self._admitted.setdefault(address, deque(maxlen=self._limit))
        self._admitted.move_to_end(address)

        if len(self._admitted) > self._max_addresses:
            self._admitted.popitem(last=False)

        now = self._clock().timestamp()

        if len(times) == self._limit and now - times[0] < self._window_seconds:
            return False

        times.append(now)

        return True


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, requests: RequestLimit, client_address: ClientAddress, note: Callable[[str], Awaitable[None]]) -> None:
        self._app = app
        self._requests = requests
        self._client_address = client_address
        self._note = note

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self._requests.admits(self._client_address.of(scope)):
            await self._app(scope, receive, send)
        else:
            await self._note(ErrorCode.RATE_LIMITED)
            await refusal_response(ErrorCode.RATE_LIMITED)(scope, receive, send)
