import asyncio
import contextlib
import pickle
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, override

from interfering_network import InterferingNetwork

from cambista.chains.base import RejectedError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Collection, Mapping

    from cambista.chains.base import ChainAdapter, Cursor, Deposit, SignedTx, Transfer, TxState

HOST = "127.0.0.1"


@asynccontextmanager
async def network_line(networks: Mapping[str, ChainAdapter]) -> AsyncGenerator[int]:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        asked = b""

        with contextlib.suppress(ConnectionError):
            asked = await reader.read()

        if not asked:
            writer.close()
            return

        asset, call, question = pickle.loads(asked)  # noqa: S301 - written by DistantNetwork

        try:
            said = await getattr(networks[asset], call)(*question)
        except RejectedError as error:
            said = error

        writer.write(pickle.dumps(said))
        writer.close()

    server = await asyncio.start_server(answer, HOST, 0)

    try:
        yield int(server.sockets[0].getsockname()[1])
    finally:
        server.close()


class DistantNetwork(InterferingNetwork):
    def __init__(self, asset: str, network: ChainAdapter, port: int) -> None:
        super().__init__(network)
        self._asset = asset
        self._port = port

    @override
    async def find_deposits(self, addresses: Collection[str], cursor: Cursor | None) -> tuple[list[Deposit], Cursor]:
        return pickle.loads(await self._ask("find_deposits", list(addresses), cursor))  # noqa: S301 - written by network_line

    @override
    async def deposit_state(self, deposit: Deposit) -> TxState:
        return pickle.loads(await self._ask("deposit_state", deposit))  # noqa: S301 - written by network_line

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        return pickle.loads(await self._ask("sign", transfer))  # noqa: S301 - written by network_line

    @override
    async def broadcast(self, tx: SignedTx) -> None:
        refusal = pickle.loads(await self._ask("broadcast", tx))  # noqa: S301 - written by network_line

        if refusal is not None:
            raise refusal

    @override
    async def tx_state(self, tx: SignedTx) -> TxState:
        return pickle.loads(await self._ask("tx_state", tx))  # noqa: S301 - written by network_line

    async def _ask(self, call: str, *question: object) -> bytes:
        reader, writer = await asyncio.open_connection(HOST, self._port)

        try:
            writer.write(pickle.dumps((self._asset, call, question)))
            writer.write_eof()

            return await reader.read()
        finally:
            writer.close()
