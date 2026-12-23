import asyncio
import contextlib
from enum import Enum
from urllib.parse import urlsplit


class Line(Enum):
    UP = "up"
    CUT = "cut"
    SILENT = "silent"


class TcpSwitch:
    def __init__(self, database_url: str) -> None:
        self._target = urlsplit(database_url)
        self._line = Line.UP
        self._writers: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None
        self.url = database_url

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        credentials = self._target.netloc.rpartition("@")[0]
        self.url = self._target._replace(netloc=f"{credentials}@127.0.0.1:{port}").geturl()

    async def stop(self) -> None:
        self.cut()

        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def cut(self) -> None:
        self._line = Line.CUT

        for writer in self._writers:
            writer.close()

        self._writers.clear()

    def silence(self) -> None:
        self._line = Line.SILENT

    def restore(self) -> None:
        self._line = Line.UP

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)

        if self._line is Line.CUT:
            writer.close()
            return

        remote_reader, remote_writer = await asyncio.open_connection(self._target.hostname, self._target.port)
        self._writers.add(remote_writer)
        await asyncio.gather(self._forward(reader, remote_writer), self._forward(remote_reader, writer))

    async def _forward(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(ConnectionError):
            while data := await reader.read(65536):
                if self._line is Line.UP:
                    writer.write(data)
                    await writer.drain()

        writer.close()
