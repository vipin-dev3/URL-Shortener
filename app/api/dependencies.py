"""FastAPI dependency providers for settings, DB, Redis, auth, rate limiting, and services."""

import logging
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request, Response, Security
from fastapi.security import APIKeyHeader
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.exceptions import RateLimitExceededError, UnauthorizedError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import constant_time_equals, hash_api_key
from app.models.api_key import ApiKey
from app.repositories.api_key import ApiKeyRepository
from app.repositories.click import ClickRepository
from app.repositories.url import UrlRepository
from app.services.analytics import AnalyticsService
from app.services.cache import UrlCacheService
from app.services.click_stream import ClickStreamService
from app.services.url import UrlService

logger = logging.getLogger(__name__)

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_app_settings(request: Request) -> Settings:
    """Return application settings from app state or fallback cache."""
    settings: Settings | None = getattr(request.app.state, "settings", None)
    return settings if settings is not None else get_settings()


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an async SQLAlchemy session from app state."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


def get_redis(request: Request) -> Redis:
    """Return the shared async Redis client from app state."""
    redis_client: Redis = request.app.state.redis
    return redis_client


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
RedisDep = Annotated[Redis, Depends(get_redis)]


def get_cache_service(redis: RedisDep, settings: SettingsDep) -> UrlCacheService:
    """Provide a UrlCacheService instance."""
    return UrlCacheService(redis=redis, settings=settings)


def get_url_service(
    db: DbSessionDep,
    cache: Annotated[UrlCacheService, Depends(get_cache_service)],
    settings: SettingsDep,
) -> UrlService:
    """Provide a UrlService wired with repository, cache, and settings."""
    repo = UrlRepository(session=db)
    return UrlService(repo=repo, cache=cache, settings=settings)


def get_click_stream_service(
    redis: RedisDep,
    settings: SettingsDep,
) -> ClickStreamService:
    """Provide a ClickStreamService for non-blocking click tracking."""
    return ClickStreamService(redis=redis, settings=settings)


def get_analytics_service(
    db: DbSessionDep,
    url_service: Annotated[UrlService, Depends(get_url_service)],
) -> AnalyticsService:
    """Provide an AnalyticsService wired with ClickRepository and UrlService."""
    click_repo = ClickRepository(session=db)
    return AnalyticsService(click_repo=click_repo, url_service=url_service)


async def require_api_key(
    db: DbSessionDep,
    settings: SettingsDep,
    raw_key: Annotated[str | None, Security(_api_key_header)],
) -> ApiKey:
    """Validate X-API-Key against hashed keys in PostgreSQL (and bootstrap key if configured)."""
    if not raw_key:
        raise UnauthorizedError("Missing X-API-Key header.")

    repo = ApiKeyRepository(session=db)
    key_hash = hash_api_key(raw_key)
    api_key = await repo.get_active_by_hash(key_hash)

    if (
        api_key is None
        and settings.bootstrap_api_key
        and constant_time_equals(raw_key, settings.bootstrap_api_key)
    ):
        api_key = await repo.ensure_key_exists(
            raw_key=raw_key,
            name=settings.bootstrap_api_key_name,
        )

    if api_key is None:
        raise UnauthorizedError("Invalid or inactive API key.")

    return api_key


ApiKeyDep = Annotated[ApiKey, Depends(require_api_key)]
UrlServiceDep = Annotated[UrlService, Depends(get_url_service)]
ClickStreamDep = Annotated[ClickStreamService, Depends(get_click_stream_service)]
AnalyticsServiceDep = Annotated[AnalyticsService, Depends(get_analytics_service)]


async def enforce_create_rate_limit(
    request: Request,
    response: Response,
    redis: RedisDep,
    settings: SettingsDep,
    api_key: ApiKeyDep,
) -> None:
    """Enforce Redis sliding-window rate limit on URL creation requests."""
    if not settings.rate_limit_enabled:
        return

    limit = api_key.rate_limit_per_min or settings.rate_limit_create_requests
    window = settings.rate_limit_create_window_seconds
    client_host = request.client.host if request.client else "unknown"
    identifier = f"create:key:{api_key.id}:{client_host}"

    limiter = SlidingWindowRateLimiter(redis=redis, key_prefix=settings.redis_key_prefix)
    try:
        result = await limiter.check(
            identifier=identifier,
            limit=limit,
            window_seconds=window,
        )
    except RedisError as exc:
        logger.warning("Rate limiter Redis check failed; failing open", exc_info=exc)
        return

    response.headers["X-RateLimit-Limit"] = str(result.limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)

    if not result.allowed:
        raise RateLimitExceededError(
            "Rate limit exceeded for URL creation.",
            details={"limit": result.limit, "window_seconds": window},
            headers={
                "Retry-After": str(result.retry_after_seconds),
                "X-RateLimit-Limit": str(result.limit),
                "X-RateLimit-Remaining": "0",
            },
        )
