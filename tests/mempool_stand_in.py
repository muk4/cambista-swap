import asyncio
import time
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aiohttp import WSMsgType, web
from bitcoin_control import BitcoinControl, Seen

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Collection

    from aiohttp.web import Request, StreamResponse

ONE_PAGE = 50


@dataclass(frozen=True)
class View:
    tip: tuple[int, str, int]
    seen: tuple[Seen, ...]

    def find(self, tx_hash: str) -> Seen | None:
        return next((one for one in self.seen if one.tx_hash == tx_hash), None)

    def spender(self, coin: tuple[str, int]) -> Seen | None:
        return next((one for one in self.seen if coin in one.spends), None)

    def coins(self, address: str) -> dict[tuple[str, int], tuple[Seen, int]]:
        return {(one.tx_hash, index): (one, value) for one in self.seen for index, (receiver, value) in enumerate(one.outputs) if receiver == address}

    def unspent(self, address: str) -> dict[tuple[str, int], tuple[Seen, int]]:
        return {coin: paid for coin, paid in self.coins(address).items() if self.spender(coin) is None}

    def confirmed_totals(self, address: str) -> tuple[int, int]:
        coins = {coin: value for coin, (one, value) in self.coins(address).items() if one.block is not None}
        spent = sum(value for coin, value in coins.items() if (spender := self.spender(coin)) is not None and spender.block is not None)

        return sum(coins.values()), spent

    def history(self, address: str) -> list[Seen]:
        coins = self.coins(address)

        return [
            one for one in reversed(self.seen) if any(receiver == address for receiver, _ in one.outputs) or any(coin in coins for coin in one.spends)
        ]


@dataclass
class StandIn:
    node: BitcoinControl
    first_block: int
    hidden: set[str] = field(default_factory=set[str])
    frozen: View | None = None
    fastest_fee: float = 2.0
    most_unspent: int = 500
    genesis_hash: str = ""
    tip_age_seconds: float = 0
    asked: Counter[str] = field(default_factory=Counter[str])
    failure: Callable[[str], web.Response | None] | None = None
    before: Callable[[str], Awaitable[None]] | None = None
    tells_news: bool = True
    listeners: dict[web.WebSocketResponse, list[str]] = field(default_factory=dict[web.WebSocketResponse, list[str]])
    connections: int = 0
    url: str = ""
    _blocks: dict[str, list[Seen]] = field(default_factory=dict[str, list[Seen]])
    _runner: web.AppRunner | None = None

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/api/v1/ws", self._listen)
        app.router.add_route("*", "/api/{path:.*}", self._answer)
        self._runner = web.AppRunner(app, shutdown_timeout=0)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{self._runner.addresses[0][1]}/api"

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    def view(self) -> View:
        return self.frozen or self.now()

    def now(self) -> View:
        height = self.node.height()
        hashes = self.node.ask_all([("getblockhash", (number,)) for number in range(self.first_block, height + 1)])

        for number, block_hash in enumerate(hashes, start=self.first_block):
            if block_hash not in self._blocks:
                self._blocks[block_hash] = self.node.block(number)

        mined = [one for block_hash in hashes for one in self._blocks[block_hash]]
        seen = [one for one in [*mined, *self.node.waiting()] if one.tx_hash not in self.hidden]
        tip = mined[-1].block
        assert tip is not None

        return View(tip, tuple(seen))

    async def tell(self, addresses: Collection[str]) -> None:
        for socket, tracked in self.listeners.items():
            news: dict[str, dict[str, list[dict[str, str]]]] = {
                address: {"mempool": [{}], "confirmed": [], "removed": []} for address in addresses if address in tracked
            }

            if news:
                await socket.send_json({"multi-address-transactions": news})

    async def _listen(self, request: Request) -> StreamResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.connections += 1
        self.listeners[socket] = []

        async for message in socket:
            if message.type is WSMsgType.TEXT:
                asked = message.json()
                self.asked["ping" if asked.get("action") == "ping" else "track"] += 1

                if "track-addresses" in asked:
                    self.listeners[socket] = asked["track-addresses"]
                elif self.tells_news:
                    await socket.send_json({"pong": True})

        self.listeners.pop(socket, None)

        return socket

    async def _answer(self, request: Request) -> web.Response:
        path = request.match_info["path"]
        self.asked[path.split("/")[0] if request.method == "GET" else "send"] += 1

        if self.before is not None:
            await self.before(path)

        if self.failure is not None and (failed := self.failure(path)) is not None:
            return failed

        if request.method == "POST":
            return self._take(await request.text())

        await asyncio.sleep(0)

        return self._read(path.split("/"))

    def _take(self, raw_tx: str) -> web.Response:
        try:
            tx_hash = self.node.ask("sendrawtransaction", raw_tx)
        except AssertionError as error:
            return web.Response(status=400, text=f"sendrawtransaction RPC error: {error.args[0]}")

        self.hidden.discard(tx_hash)

        return web.Response(text=tx_hash)

    def _read(self, path: list[str]) -> web.Response:
        match path:
            case ["block-height", "0"]:
                answer = web.Response(text=self.genesis_hash or self.node.ask("getblockhash", 0))
            case ["v1", "fees", "recommended"]:
                answer = web.json_response({"fastestFee": self.fastest_fee, "halfHourFee": 1, "hourFee": 1, "economyFee": 1, "minimumFee": 1})
            case ["blocks", "tip", "hash"]:
                answer = web.Response(text=self.view().tip[1])
            case ["block", block_hash]:
                block = self.view().tip
                assert block[1] == block_hash
                answer = web.json_response({"id": block_hash, "height": block[0], "timestamp": int(time.time() - self.tip_age_seconds)})
            case ["address", address, *what]:
                answer = self._about_address(address, what)
            case ["tx", tx_hash, "outspend", output]:
                answer = web.json_response(self._spend(self.view().spender((tx_hash, int(output)))))
            case ["tx", tx_hash, *what]:
                answer = self._about_transaction(tx_hash, what)
            case _:
                answer = web.Response(status=404, text="Not found")

        return answer

    def _about_address(self, address: str, what: list[str]) -> web.Response:
        view = self.view()

        if what == ["txs"]:
            return web.json_response([self._shown(one) for one in view.history(address)[:ONE_PAGE]])

        if what != ["utxo"]:
            received, spent = view.confirmed_totals(address)

            return web.json_response({"address": address, "chain_stats": {"funded_txo_sum": received, "spent_txo_sum": spent}})

        unspent = view.unspent(address)

        if len(unspent) > self.most_unspent:
            return web.Response(status=400, text=f"Too many unspent transaction outputs (>{self.most_unspent})")

        return web.json_response(
            [{"txid": tx_hash, "vout": index, "status": self._status(one), "value": value} for (tx_hash, index), (one, value) in unspent.items()]
        )

    def _about_transaction(self, tx_hash: str, what: list[str]) -> web.Response:
        view = self.view()
        found = view.find(tx_hash)

        if found is None:
            return web.Response(status=404, text="Transaction not found")

        if what == ["hex"]:
            return web.Response(text=self.node.ask("getrawtransaction", tx_hash))

        if what == ["outspends"]:
            return web.json_response([self._spend(view.spender((tx_hash, index))) for index in range(len(found.outputs))])

        return web.json_response(self._shown(found))

    def _spend(self, spender: Seen | None) -> dict[str, Any]:
        return {"spent": False} if spender is None else {"spent": True, "txid": spender.tx_hash, "vin": 0, "status": self._status(spender)}

    def _status(self, one: Seen) -> dict[str, Any]:
        if one.block is None:
            return {"confirmed": False}

        return {"confirmed": True, "block_height": one.block[0], "block_hash": one.block[1], "block_time": one.block[2]}

    def _shown(self, one: Seen) -> dict[str, Any]:
        return {
            "txid": one.tx_hash,
            "vin": [{"txid": tx_hash, "vout": output} for tx_hash, output in one.spends],
            "vout": [{"scriptpubkey_address": address, "value": value} for address, value in one.outputs],
            "status": self._status(one),
        }

    def freeze(self) -> None:
        self.frozen = self.now()


@asynccontextmanager
async def mempool_stand_in(genesis_hash: str) -> AsyncGenerator[StandIn]:
    provider = StandIn(BitcoinControl("http://127.0.0.1"), 0, frozen=View((500, "a" * 64, 0), ()), genesis_hash=genesis_hash)
    await provider.start()

    try:
        yield provider
    finally:
        await provider.stop()
