import asyncio
import logging

import httpx
from pydantic import BaseModel, ValidationError

LONGEST_TOKEN = 2048

logger = logging.getLogger(__name__)


class _Verdict(BaseModel):
    success: bool


class TurnstileCheck:
    def __init__(self, url: str, secret_key: str, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._url = url
        self._secret_key = secret_key
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    async def passes(self, token: str) -> bool:
        if not self._secret_key:
            logger.warning("Turnstile has no secret key, so everyone is refused")

            return False

        if not (0 < len(token) <= LONGEST_TOKEN and token.isascii()):
            return False

        try:
            return await self._verdict(token)
        except (httpx.HTTPError, TimeoutError, ValidationError) as error:
            logger.warning("Turnstile could not be asked, so the visitor is refused: %s", type(error).__name__)

            return False

    async def _verdict(self, token: str) -> bool:
        async with asyncio.timeout(self._timeout_seconds), httpx.AsyncClient(transport=self._transport) as client:
            response = await client.post(self._url, data={"secret": self._secret_key, "response": token})

        response.raise_for_status()

        return _Verdict.model_validate_json(response.content, strict=True).success
