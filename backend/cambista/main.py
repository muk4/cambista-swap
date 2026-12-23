import os
import signal
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from cambista.api.health import health_router
from cambista.config import Config, load_config
from cambista.db.database import MIGRATIONS_DIRECTORY, Database
from cambista.services.health import Health
from cambista.services.migrations import Migrations

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from pathlib import Path


def stop_this_process() -> None:
    signal.raise_signal(signal.SIGTERM)


def create_app(config: Config, migrations_directory: Path = MIGRATIONS_DIRECTORY, stop_process: Callable[[], None] = stop_this_process) -> FastAPI:
    database = Database(config, migrations_directory)
    migrations = Migrations(database, config.migration_retry_seconds, stop_process)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await database.open()

        try:
            await migrations.start(config.migration_startup_wait_seconds)

            yield
        finally:
            await migrations.stop(config.database_connect_timeout_seconds)
            await database.close()

    app = FastAPI(title="cambista-swap", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[config.frontend_origin], allow_methods=["GET"])
    app.include_router(health_router(Health(database, migrations, config.health_timeout_seconds)))

    return app


def create_app_from_environment() -> FastAPI:
    return create_app(load_config(os.environ))
