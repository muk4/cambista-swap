import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from httpx import ASGITransport, AsyncClient

from cambista.config import Config
from cambista.db.database import MIGRATIONS_DIRECTORY
from cambista.main import create_app

PATIENCE_SECONDS = 15


@asynccontextmanager
async def serving(config: Config, migrations: Path | None = None) -> AsyncGenerator[AsyncClient]:
    stop_requests: list[str] = []
    app = create_app(config, migrations or MIGRATIONS_DIRECTORY, lambda: stop_requests.append("stop"))

    async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client

    assert stop_requests == [], "The server asked to be stopped"


async def health(client: AsyncClient) -> tuple[int, str]:
    response = await client.get("/health")

    return response.status_code, response.text


async def wait_until_healthy(client: AsyncClient) -> None:
    async with asyncio.timeout(PATIENCE_SECONDS):
        while True:
            if await health(client) == (200, "OK"):
                return

            await asyncio.sleep(0.05)
