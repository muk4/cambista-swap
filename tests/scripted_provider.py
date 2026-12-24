import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from aiohttp import web
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED

from cambista.config import Config

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping

API_KEY = "not-a-real-key-Zx81"
DEVNET_GENESIS_HASH = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"

SILENCE = object()
LOST_CONNECTION = "a lost connection"
BROKEN_ANSWER = "a connection lost in the middle of an answer"
PLENTY_SECONDS = 30


@dataclass
class ScriptedProvider:
    url: str = ""
    answers: dict[str, object] = field(default_factory=lambda: {"eth_chainId": "0xaa36a7", "getGenesisHash": DEVNET_GENESIS_HASH})
    status: int = 200
    raw_answer: str | None = None
    is_silent: bool = False
    delay_seconds: float = 0
    asked: Counter[str] = field(default_factory=Counter[str])
    questions: list[tuple[str, list[object]]] = field(default_factory=list[tuple[str, list[object]]])
    closing: asyncio.Event = field(default_factory=asyncio.Event)

    async def answer(self, request: web.Request) -> web.StreamResponse:
        question = await request.json()
        method = question["method"]
        self.asked[method] += 1
        self.questions.append((method, question["params"]))
        found = self.answers.get(method)
        await asyncio.sleep(self.delay_seconds)

        if callable(found):
            found = found(*question["params"])

        if self.is_silent or found is SILENCE:
            await self.closing.wait()

        if found == LOST_CONNECTION and request.transport is not None:
            request.transport.close()

        if found == BROKEN_ANSWER and request.transport is not None:
            unfinished = web.StreamResponse(headers={"Content-Type": "application/json", "Content-Length": "1000"})
            await unfinished.prepare(request)
            await unfinished.write(b'{"jsonrpc"')
            request.transport.close()

            return unfinished

        if self.raw_answer is not None:
            return web.Response(text=self.raw_answer, status=self.status, content_type="application/json")

        answer = {"error": found.content} if isinstance(found, Failure) else {"result": found}

        return web.json_response(
            {"jsonrpc": "2.0", "id": question["id"], **answer}, status=found.status if isinstance(found, Failure) else self.status
        )


@dataclass(frozen=True)
class Failure:
    code: int
    message: str
    data: object = None
    status: int = 200

    @property
    def content(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "data": self.data}


TRY_LATER = [
    Failure(429, "Your app has exceeded its compute units per second capacity."),
    Failure(429, "Your app has exceeded its compute units per second capacity.", status=429),
    Failure(-32005, "limit exceeded"),
    Failure(-32000, "Unable to complete request at this time."),
    Failure(-32000, "Unable to complete request at this time.", status=503),
    Failure(-32603, "internal server error", status=500),
    Failure(-32000, "Request timed out. Client should retry."),
    LOST_CONNECTION,
    BROKEN_ANSWER,
]


def in_turn(*answers: object) -> Callable[..., object]:
    left = list(answers)

    return lambda *_: left.pop(0) if len(left) > 1 else left[0]


def config_on(provider: ScriptedProvider, seconds: float = PLENTY_SECONDS, check_seconds: float = PLENTY_SECONDS) -> Config:
    config = Config(database_url="", alchemy_api_key=API_KEY, payout_seed=PAYOUT_SEED, deposit_seed=DEPOSIT_SEED)

    return replace(
        config,
        ethereum=replace(config.ethereum, provider_url=provider.url, call_seconds=seconds, estimate_seconds=check_seconds),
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
        provider.closing.set()
        await runner.cleanup()
