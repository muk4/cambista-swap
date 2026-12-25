from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from decimal import Decimal

    from asyncpg.pool import PoolConnectionProxy


async def read_prices(connection: PoolConnectionProxy) -> dict[str, Decimal]:
    return {str(record["asset"]): record["price_usd"] for record in await connection.fetch("SELECT asset, price_usd FROM prices")}


async def are_prices_older(connection: PoolConnectionProxy, assets: Collection[str], seconds: float) -> bool:
    query = "SELECT EXISTS (SELECT FROM prices WHERE asset = ANY($1) AND updated_at < now() - make_interval(secs => $2))"

    return await connection.fetchval(query, assets, seconds)


async def save_prices(connection: PoolConnectionProxy, prices_usd: Mapping[str, Decimal]) -> None:
    await connection.executemany(
        "INSERT INTO prices (asset, price_usd) VALUES ($1, $2) ON CONFLICT (asset) DO UPDATE SET price_usd = excluded.price_usd, updated_at = now()",
        sorted(prices_usd.items()),
    )
