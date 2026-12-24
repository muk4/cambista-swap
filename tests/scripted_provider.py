import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aiohttp import web

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

API_KEY = "not-a-real-key-Zx81"


SILENCE = object()


@dataclass
class ScriptedProvider:
    url: str = ""
    answers: dict[str, object] = field(default_factory=lambda: {"eth_chainId": "0xaa36a7"})
    status: int = 200
    raw_answer: str | None = None
    is_silent: bool = False
    asked: Counter[str] = field(default_factory=Counter[str])
    closing: asyncio.Event = field(default_factory=asyncio.Event)

    async def answer(self, request: web.Request) -> web.Response:
        question = await request.json()
        method = question["method"]
        self.asked[method] += 1
        found = self.answers.get(method)

        if callable(found):
            found = found(*question["params"])

        if self.is_silent or found is SILENCE:
            await self.closing.wait()

        if self.raw_answer is not None:
            return web.Response(text=self.raw_answer, status=self.status, content_type="application/json")

        answer = {"error": found.content} if isinstance(found, Failure) else {"result": found}

        return web.json_response({"jsonrpc": "2.0", "id": question["id"], **answer}, status=self.status)


@dataclass(frozen=True)
class Failure:
    code: int
    message: str

    @property
    def content(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message}


@asynccontextmanager
async def scripted_provider() -> AsyncGenerator[ScriptedProvider]:
    provider = ScriptedProvider()
    app = web.Application()
    app.router.add_post("/v2/{key}", provider.answer)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    provider.url = f"http://127.0.0.1:{runner.addresses[0][1]}/v2"

    try:
        yield provider
    finally:
        provider.closing.set()
        await runner.cleanup()
