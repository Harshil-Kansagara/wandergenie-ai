import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class LateServer:
    """An address in front of PostgreSQL that a test can open and close, as in an outage."""

    def __init__(self, host: str, port: int) -> None:
        """host and port: the real PostgreSQL."""
        self._target = (host, port)
        self._writers: list[asyncio.StreamWriter] = []
        self._server: asyncio.Server | None = None
        self.port = 0

    async def open(self) -> None:
        """Listen, at the same port as before."""
        self._server = await asyncio.start_server(self._connect, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        """Refuse new connections, and cut the open ones."""
        self._server.close()
        for writer in self._writers:
            writer.close()
        self._writers.clear()

    async def _connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        target_reader, target_writer = await asyncio.open_connection(*self._target)
        self._writers += [writer, target_writer]
        await asyncio.gather(self._copy(reader, target_writer), self._copy(target_reader, writer))

    async def _copy(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(65_536):
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass  # the other side is gone
        finally:
            writer.close()


@asynccontextmanager
async def open_late_server(host: str, port: int) -> AsyncIterator[LateServer]:
    """Reserve a port, but do not listen yet."""
    server = LateServer(host, port)
    await server.open()
    await server.close()
    try:
        yield server
    finally:
        await server.close()
