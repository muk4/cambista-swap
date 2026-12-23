from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import asyncpg


@asynccontextmanager
async def session(database_url: str) -> AsyncGenerator[asyncpg.Connection]:
    connection = await asyncpg.connect(database_url)

    try:
        yield connection
    finally:
        await connection.close()


async def first_column(database_url: str, query: str) -> list[object]:
    async with session(database_url) as connection:
        return [record[0] for record in await connection.fetch(query)]
