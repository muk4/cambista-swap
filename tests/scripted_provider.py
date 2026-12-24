import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from aiohttp import web
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED

from cambista.config import Config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

API_KEY = "not-a-real-key-Zx81"
NEVER = object()
NEVER_SECONDS = 4
DEVNET_GENESIS_HASH = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"


@dataclass
class ScriptedProvider:
    url: str = ""
    answers: dict[str, object] = field(default_factory=lambda: {"eth_chainId": "0xaa36a7", "getGenesisHash": DEVNET_GENESIS_HASH})
    status: int = 200
    raw_answer: str | None = None
    delay_seconds: float = 0
    asked: Counter[str] = field(default_factory=Counter[str])
    questions: list[tuple[str, list[object]]] = field(default_factory=list[tuple[str, list[object]]])

    async def answer(self, request: web.Request) -> web.Response:
        question = await request.json()
        method = question["method"]
        self.asked[method] += 1
        self.questions.append((method, question["params"]))
        await asyncio.sleep(self.delay_seconds)

        if self.raw_answer is not None:
            return web.Response(text=self.raw_answer, status=self.status, content_type="application/json")

        found = self.answers[method]
        found = found(question["params"]) if callable(found) else found

        if found is NEVER:
            await asyncio.sleep(NEVER_SECONDS)

        answer = {"error": found.content} if isinstance(found, Failure) else {"result": found}

        return web.json_response({"jsonrpc": "2.0", "id": question["id"], **answer}, status=self.status)


@dataclass(frozen=True)
class Failure:
    code: int
    message: str
    data: object = None

    @property
    def content(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "data": self.data}


def config_on(provider: ScriptedProvider, seconds: float, check_seconds: float = 2) -> Config:
    config = Config(database_url="", alchemy_api_key=API_KEY, payout_seed=PAYOUT_SEED, deposit_seed=DEPOSIT_SEED)

    return replace(
        config,
        ethereum=replace(config.ethereum, provider_url=provider.url, call_seconds=seconds),
        solana=replace(config.solana, provider_url=provider.url, call_seconds=seconds, check_seconds=check_seconds),
    )


@asynccontextmanager
async def scripted_provider(answers: Mapping[str, object] | None = None) -> AsyncGenerator[ScriptedProvider]:
    provider = ScriptedProvider()
    provider.answers |= answers or {}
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
        await runner.cleanup()
