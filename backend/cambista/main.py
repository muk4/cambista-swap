import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from cambista.api.health import health_router
from cambista.config import Config, load_config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.services.health import Health


def create_app(config: Config, migrations: Path = MIGRATIONS_DIRECTORY) -> FastAPI:
    database = Database(config, migrations)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await database.open()

        try:
            yield
        finally:
            await database.close()

    app = FastAPI(title="cambista-swap", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[config.frontend_origin], allow_methods=["GET"])
    app.include_router(health_router(Health(database, config.health_timeout_seconds)))

    return app


def create_app_from_environment() -> FastAPI:
    return create_app(load_config(os.environ))
