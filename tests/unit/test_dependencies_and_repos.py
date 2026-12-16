"""Unit tests for API dependencies, repositories, cache error paths, and edge validations."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.api.dependencies import (
    get_analytics_service,
    get_app_settings,
    get_cache_service,
    get_click_stream_service,
    get_url_service,
    require_api_key,
)
from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import hash_api_key
from app.core.user_agent import parse_user_agent
from app.models.api_key import ApiKey
from app.models.url import Url
from app.repositories.api_key import ApiKeyRepository
from app.repositories.url import UrlRepository
from app.schemas.url import UrlCacheEntry, UrlCreateRequest, UrlUpdateRequest
from app.services.cache import UrlCacheService
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError


@pytest.mark.unit
async def test_require_api_key_db_and_bootstrap_paths() -> None:
    """Verify require_api_key resolves active DB keys, bootstrap keys, and rejects invalid."""
    settings = Settings(bootstrap_api_key="boot-secret-1234", bootstrap_api_key_name="boot")

    with pytest.raises(UnauthorizedError):
        await require_api_key(db=AsyncMock(), settings=settings, raw_key=None)

    # Active DB key hit
    active_key = ApiKey(
        id=uuid.uuid4(),
        name="prod",
        key_prefix="prod-123",
        key_hash=hash_api_key("prod-key-xyz"),
        is_active=True,
        created_at=datetime.now(UTC),
    )
    session = AsyncMock()
    res_hit = MagicMock()
    res_hit.scalar_one_or_none.return_value = active_key
    session.execute = AsyncMock(return_value=res_hit)

    resolved = await require_api_key(db=session, settings=settings, raw_key="prod-key-xyz")
    assert resolved.id == active_key.id

    # Invalid key rejected
    res_miss = MagicMock()
    res_miss.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=res_miss)
    with pytest.raises(UnauthorizedError):
        await require_api_key(db=session, settings=settings, raw_key="wrong-key")

    # Bootstrap key auto-created on first use
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    boot = await require_api_key(db=session, settings=settings, raw_key="boot-secret-1234")
    assert boot.name == "boot"
    session.add.assert_called_once()


@pytest.mark.unit
async def test_api_key_and_url_repositories() -> None:
    """Verify repository query construction, commits, and IntegrityError rollbacks."""
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    session.rollback = AsyncMock()

    api_repo = ApiKeyRepository(session=session)
    key = ApiKey(
        id=uuid.uuid4(),
        name="k",
        key_prefix="k",
        key_hash="h" * 64,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    await api_repo.touch_last_used(key)
    assert key.last_used_at is not None

    url_repo = UrlRepository(session=session)

    seq_res = MagicMock()
    seq_res.scalar_one.return_value = 42
    session.execute = AsyncMock(return_value=seq_res)
    assert await url_repo.next_sequence_id() == 42

    url_obj = Url(
        id=uuid.uuid4(),
        short_code="abc123",
        original_url="https://example.com",
        is_custom_alias=False,
        is_active=True,
        click_count=0,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    get_res = MagicMock()
    get_res.scalar_one_or_none.return_value = url_obj
    session.execute = AsyncMock(return_value=get_res)
    assert await url_repo.get_by_short_code("abc123") == url_obj
    assert await url_repo.short_code_exists("abc123") is True

    created = await url_repo.create(
        short_code="new123",
        original_url="https://example.com",
        is_custom_alias=False,
        expires_at=None,
        api_key_id=None,
    )
    assert created.short_code == "new123"

    # IntegrityError triggers rollback
    session.commit = AsyncMock(side_effect=IntegrityError("dup", {}, Exception("dup")))
    with pytest.raises(IntegrityError):
        await url_repo.create(
            short_code="dup",
            original_url="https://example.com",
            is_custom_alias=True,
            expires_at=None,
            api_key_id=None,
        )
    session.rollback.assert_awaited()

    session.commit = AsyncMock()
    await url_repo.save(url_obj)
    await url_repo.soft_delete(url_obj)
    assert url_obj.deleted_at is not None
    assert url_obj.is_active is False

    count_res = MagicMock()
    count_res.scalar_one.return_value = 1
    rows_res = MagicMock()
    rows_scalars = MagicMock()
    rows_scalars.all.return_value = [url_obj]
    rows_res.scalars.return_value = rows_scalars
    session.execute = AsyncMock(side_effect=[count_res, rows_res])

    items, total = await url_repo.list_paginated(
        api_key_id=uuid.uuid4(), is_active=True, search="abc"
    )
    assert total == 1 and len(items) == 1


@pytest.mark.unit
async def test_cache_error_resilience_and_di_factories() -> None:
    """Verify Redis error tolerance across cache methods and DI helper factories."""
    settings = Settings()
    redis = AsyncMock()
    redis.register_script = MagicMock(return_value=AsyncMock(side_effect=RedisError("err")))
    redis.set = AsyncMock(side_effect=RedisError("err"))
    redis.delete = AsyncMock(side_effect=RedisError("err"))
    cache = UrlCacheService(redis=redis, settings=settings)

    entry = UrlCacheEntry(
        url_id=uuid.uuid4(),
        original_url="https://example.com",
        is_active=True,
        expires_at=None,
    )
    await cache.set("k", entry)
    await cache.set_negative("k")
    await cache.invalidate("k")
    await cache.invalidate()
    assert await cache.acquire_lock("k") is None
    await cache.release_lock("k", "tok")

    req = MagicMock()
    req.app.state.settings = settings
    assert get_app_settings(req) is settings
    assert isinstance(get_cache_service(redis, settings), UrlCacheService)
    url_svc = get_url_service(AsyncMock(), cache, settings)
    assert get_click_stream_service(redis, settings) is not None
    assert get_analytics_service(AsyncMock(), url_svc) is not None


@pytest.mark.unit
def test_extra_user_agent_and_schema_validation_branches() -> None:
    """Verify remaining UA branches and Url schema past-expiry validation."""
    assert parse_user_agent("Opera/9.80 (Macintosh; Intel Mac OS X) OPR/95.0").browser == "Opera"
    assert parse_user_agent("Mozilla/5.0 (X11; CrOS x86_64) Chrome/120.0").os == "ChromeOS"
    assert parse_user_agent("Mozilla/5.0 (Linux; Android 14; Mobile) Chrome/120.0").device_type == (
        "mobile"
    )
    assert parse_user_agent("python-httpx/0.28.0").browser == "httpx"
    assert parse_user_agent("MyCustomCrawler/1.0").browser == "Bot"

    past = datetime.now(UTC) - timedelta(minutes=5)
    with pytest.raises(ValueError):
        UrlCreateRequest(original_url="https://example.com", expires_at=past)
    with pytest.raises(ValueError):
        UrlUpdateRequest(expires_at=past)
    with pytest.raises(ValueError):
        UrlUpdateRequest(expires_at=datetime.now(UTC) + timedelta(days=1), clear_expiry=True)
