from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.domain.faucet import Claim


async def delete_claims_before(connection: PoolConnectionProxy, latest: datetime) -> None:
    await connection.execute("DELETE FROM faucet_claims WHERE created_at <= $1", latest)


async def has_claim(connection: PoolConnectionProxy, ip: str, address: str) -> bool:
    return await connection.fetchval("SELECT EXISTS (SELECT FROM faucet_claims WHERE ip = $1 OR address = $2)", ip, address)


async def count_claims(connection: PoolConnectionProxy, asset: str) -> int:
    return await connection.fetchval("SELECT count(*) FROM faucet_claims WHERE asset = $1", asset)


async def insert_claim(connection: PoolConnectionProxy, claim: Claim, payment_id: int, at: datetime) -> bool:
    query = """
        INSERT INTO faucet_claims (ip, address, asset, payment_id, created_at) VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT DO NOTHING RETURNING true
    """

    return await connection.fetchval(query, claim.ip, claim.address, claim.asset, payment_id, at) is True
