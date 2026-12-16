"""Unit tests for UrlCacheService and UrlService cache-aside & stampede behavior."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.core.config import Settings
from app.core.exceptions import ConflictError, GoneError, NotFoundError
from app.models.url import Url
from app.schemas.url import UrlCacheEntry, UrlCreateRequest
from app.services.cache import UrlCacheService
from app.services.url import UrlService
from redis.exceptions import RedisError


def _make_url(
    *,
    short_code: str = "abc123",
    original_url: str = "https://example.com",
    is_active: bool = True,
    expires_at: datetime | None = None,
    is_custom_alias: bool = False,
) -> Url:
    now = datetime.now(UTC)
    return Url(
        id=uuid.uuid4(),
        short_code=short_code,
        original_url=original_url,
        is_custom_alias=is_custom_alias,
        is_active=is_active,
        expires_at=expires_at,
        click_count=0,
        api_key_id=uuid.uuid4(),
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )


@pytest.mark.unit
async def test_cache_service_ttl_and_operations() -> None:
    """Verify expiry-aware TTL calculation, hit/miss/negative caching, and fail-open reads."""
    settings = Settings(cache_ttl_seconds=3600, negative_cache_ttl_seconds=60)
    redis = AsyncMock()
    redis.register_script = MagicMock(return_value=AsyncMock(return_value=1))
    cache = UrlCacheService(redis=redis, settings=settings)

    assert cache.compute_ttl_seconds(None) == 3600
    assert cache.compute_ttl_seconds(datetime.now(UTC) + timedelta(seconds=120)) in (119, 120)
    assert cache.compute_ttl_seconds(datetime.now(UTC) + timedelta(days=5)) == 3600
    assert cache.compute_ttl_seconds(datetime.now(UTC) - timedelta(seconds=5)) == 0

    entry = UrlCacheEntry(
        url_id=uuid.uuid4(),
        original_url="https://example.com",
        is_active=True,
        expires_at=None,
    )
    await cache.set("xyz", entry)
    redis.set.assert_awaited_once()

    # Expired entries are not written to cache
    redis.set.reset_mock()
    expired_entry = UrlCacheEntry(
        url_id=uuid.uuid4(),
        original_url="https://example.com",
        is_active=True,
        expires_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    await cache.set("expired", expired_entry)
    redis.set.assert_not_awaited()

    # Negative cache sentinel
    redis.get = AsyncMock(return_value="__NOT_FOUND__")
    assert await cache.get("missing") == "NOT_FOUND"

    # Redis outage degrades gracefully on read
    redis.get = AsyncMock(side_effect=RedisError("timeout"))
    assert await cache.get("xyz") is None

    # Lock acquire & release
    redis.set = AsyncMock(return_value=True)
    token = await cache.acquire_lock("xyz")
    assert token is not None
    await cache.release_lock("xyz", token)


@pytest.mark.unit
async def test_url_service_create_and_resolve_cache_paths() -> None:
    """Verify create warms cache and resolve handles hit, miss, negative, expiry, and stampede."""
    settings = Settings(base_url="https://sho.rt")
    repo = AsyncMock()
    cache = AsyncMock(spec=UrlCacheService)
    service = UrlService(repo=repo, cache=cache, settings=settings)
    owner_id = uuid.uuid4()

    # Create auto-generated short URL
    repo.next_sequence_id = AsyncMock(return_value=10)
    repo.short_code_exists = AsyncMock(return_value=False)
    created_url = _make_url(short_code="1A2B3C")
    repo.create = AsyncMock(return_value=created_url)

    resp = await service.create_short_url(
        UrlCreateRequest(original_url="https://example.com/docs"),
        api_key_id=owner_id,
    )
    assert resp.short_code == "1A2B3C"
    assert resp.short_url == "https://sho.rt/1A2B3C"
    cache.set.assert_awaited_once()

    # Conflict on duplicate custom alias
    repo.short_code_exists = AsyncMock(return_value=True)
    with pytest.raises(ConflictError):
        await service.create_short_url(
            UrlCreateRequest(original_url="https://example.com", custom_alias="taken"),
            api_key_id=owner_id,
        )

    # Cache hit skips DB
    repo.get_by_short_code.reset_mock()
    cache.get = AsyncMock(
        return_value=UrlCacheEntry(
            url_id=created_url.id,
            original_url="https://example.com/docs",
            is_active=True,
            expires_at=None,
        )
    )
    resolved = await service.resolve_short_url("1A2B3C")
    assert resolved.original_url == "https://example.com/docs"
    repo.get_by_short_code.assert_not_awaited()

    # Negative cache hit raises NotFound without DB call
    cache.get = AsyncMock(return_value="NOT_FOUND")
    with pytest.raises(NotFoundError):
        await service.resolve_short_url("unknown")
    repo.get_by_short_code.assert_not_awaited()

    # Cache miss -> DB miss -> sets negative cache
    cache.get = AsyncMock(return_value=None)
    cache.acquire_lock = AsyncMock(return_value="tok-1")
    repo.get_by_short_code = AsyncMock(return_value=None)
    with pytest.raises(NotFoundError):
        await service.resolve_short_url("missing-db")
    cache.set_negative.assert_awaited_once_with("missing-db")
    cache.release_lock.assert_awaited_once_with("missing-db", "tok-1")

    # Expired cached entry invalidates cache and raises 410 Gone
    cache.invalidate.reset_mock()
    cache.get = AsyncMock(
        return_value=UrlCacheEntry(
            url_id=uuid.uuid4(),
            original_url="https://example.com",
            is_active=True,
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )
    with pytest.raises(GoneError):
        await service.resolve_short_url("expired")
    cache.invalidate.assert_awaited_once_with("expired")

    # Stampede protection: when lock is held, waits and reads cache populated by peer
    cache.get = AsyncMock(
        side_effect=[
            None,
            UrlCacheEntry(
                url_id=created_url.id,
                original_url="https://peer-populated.example",
                is_active=True,
                expires_at=None,
            ),
        ]
    )
    cache.acquire_lock = AsyncMock(return_value=None)
    repo.get_by_short_code.reset_mock()
    peer_resolved = await service.resolve_short_url("hot-key")
    assert peer_resolved.original_url == "https://peer-populated.example"
    repo.get_by_short_code.assert_not_awaited()
