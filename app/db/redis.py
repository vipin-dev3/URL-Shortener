"""Async Redis client factory and lifecycle helpers."""

from redis.asyncio import ConnectionPool, Redis

from app.core.config import Settings


def create_redis_client(settings: Settings) -> Redis:
    """Create an async Redis client backed by a connection pool."""
    pool = ConnectionPool.from_url(
        settings.redis_url,
        decode_responses=True,
        max_connections=50,
    )
    return Redis(connection_pool=pool)


async def close_redis_client(client: Redis) -> None:
    """Close the Redis client and its underlying connection pool."""
    await client.aclose()
