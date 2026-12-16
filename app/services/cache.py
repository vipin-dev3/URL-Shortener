"""Redis cache-aside service with negative caching and stampede protection."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.schemas.url import UrlCacheEntry

logger = logging.getLogger(__name__)

_NEGATIVE_SENTINEL = "__NOT_FOUND__"

_RELEASE_LOCK_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


class UrlCacheService:
    """Manages short-code resolution caching in Redis."""

    def __init__(self, redis: Redis, settings: Settings) -> None:
        self._redis = redis
        self._settings = settings
        self._release_script = self._redis.register_script(_RELEASE_LOCK_LUA)

    def _url_key(self, short_code: str) -> str:
        return f"{self._settings.redis_key_prefix}:url:{short_code}"

    def _lock_key(self, short_code: str) -> str:
        return f"{self._settings.redis_key_prefix}:lock:url:{short_code}"

    def compute_ttl_seconds(self, expires_at: datetime | None) -> int:
        """Compute cache TTL respecting link expiration."""
        default_ttl = self._settings.cache_ttl_seconds
        if expires_at is None:
            return default_ttl

        normalized = (
            expires_at.replace(tzinfo=UTC)
            if expires_at.tzinfo is None
            else expires_at.astimezone(UTC)
        )
        remaining = int((normalized - datetime.now(UTC)).total_seconds())
        if remaining <= 0:
            return 0
        return min(default_ttl, remaining)

    async def get(self, short_code: str) -> UrlCacheEntry | Literal["NOT_FOUND"] | None:
        """Look up a short code in Redis; returns None on miss."""
        try:
            raw = await self._redis.get(self._url_key(short_code))
        except RedisError as exc:
            logger.warning("Redis GET failed during cache lookup", exc_info=exc)
            return None

        if raw is None:
            return None
        if raw == _NEGATIVE_SENTINEL:
            return "NOT_FOUND"
        return UrlCacheEntry.model_validate_json(raw)

    async def set(self, short_code: str, entry: UrlCacheEntry) -> None:
        """Store a resolved URL entry in Redis with an expiry-aware TTL."""
        ttl = self.compute_ttl_seconds(entry.expires_at)
        if ttl <= 0:
            return
        try:
            await self._redis.set(
                self._url_key(short_code),
                entry.model_dump_json(),
                ex=ttl,
            )
        except RedisError as exc:
            logger.warning("Redis SET failed during cache population", exc_info=exc)

    async def set_negative(self, short_code: str) -> None:
        """Cache a short-lived negative sentinel for missing short codes."""
        try:
            await self._redis.set(
                self._url_key(short_code),
                _NEGATIVE_SENTINEL,
                ex=self._settings.negative_cache_ttl_seconds,
            )
        except RedisError as exc:
            logger.warning("Redis SET failed during negative caching", exc_info=exc)

    async def invalidate(self, *short_codes: str) -> None:
        """Delete one or more short-code cache entries."""
        keys = [self._url_key(code) for code in short_codes if code]
        if not keys:
            return
        try:
            await self._redis.delete(*keys)
        except RedisError as exc:
            logger.warning("Redis DEL failed during cache invalidation", exc_info=exc)

    async def acquire_lock(self, short_code: str) -> str | None:
        """Acquire a short-lived distributed lock to mitigate cache stampedes."""
        token = uuid.uuid4().hex
        try:
            acquired = await self._redis.set(
                self._lock_key(short_code),
                token,
                nx=True,
                ex=self._settings.cache_lock_ttl_seconds,
            )
            return token if acquired else None
        except RedisError as exc:
            logger.warning("Redis lock acquisition failed", exc_info=exc)
            return None

    async def release_lock(self, short_code: str, token: str) -> None:
        """Release the stampede lock only if the caller still owns the token."""
        try:
            await self._release_script(keys=[self._lock_key(short_code)], args=[token])
        except RedisError as exc:
            logger.warning("Redis lock release failed", exc_info=exc)
