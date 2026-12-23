from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class Config:
    database_url: str = field(repr=False)
    frontend_origin: str = "http://localhost:4200"
    database_max_connections: int = 6
    database_connect_timeout_seconds: float = 2
    database_lock_timeout_seconds: float = 5
    database_statement_timeout_seconds: float = 15
    database_command_timeout_seconds: float = 20
    health_timeout_seconds: float = 2.5
    migration_startup_wait_seconds: float = 10
    migration_retry_seconds: float = 5


def load_config(environment: Mapping[str, str]) -> Config:
    database_url = environment.get("DATABASE_URL")

    if not database_url:
        message = "DATABASE_URL is not set"
        raise ValueError(message)

    return Config(database_url=database_url, frontend_origin=environment.get("FRONTEND_ORIGIN") or Config.frontend_origin)
