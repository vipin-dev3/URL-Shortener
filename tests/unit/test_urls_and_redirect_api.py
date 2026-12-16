"""API tests for URL creation, auth, rate limiting, and public redirect endpoints."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.api.dependencies import (
    get_click_stream_service,
    get_db_session,
    get_redis,
    get_url_service,
    require_api_key,
)
from app.core.config import Settings
from app.core.exceptions import ConflictError, GoneError, NotFoundError
from app.models.api_key import ApiKey
from app.schemas.url import UrlCacheEntry, UrlResponse
from app.services.click_stream import ClickStreamService
from app.services.url import UrlService
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


def _fake_api_key() -> ApiKey:
    return ApiKey(
        id=uuid.uuid4(),
        name="test-key",
        key_prefix="test-prefix",
        key_hash="a" * 64,
        is_active=True,
        rate_limit_per_min=None,
        created_at=datetime.now(UTC),
    )


def _build_test_app(*, redirect_status_code: int = 302, rate_limit_enabled: bool = True) -> FastAPI:
    from app.main import create_app

    settings = Settings(
        app_env="test",
        log_format="console",
        base_url="https://sho.rt",
        redirect_status_code=redirect_status_code,  # type: ignore[arg-type]
        rate_limit_enabled=rate_limit_enabled,
        rate_limit_create_requests=2,
        rate_limit_create_window_seconds=60,
    )
    return create_app(settings=settings)


@pytest.mark.unit
async def test_create_url_requires_valid_api_key() -> None:
    """POST /api/v1/urls returns 401 when X-API-Key header is missing."""
    app = _build_test_app(rate_limit_enabled=False)
    mock_db = AsyncMock()
    mock_redis = AsyncMock()
    app.dependency_overrides[get_db_session] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_redis

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/v1/urls", json={"original_url": "https://example.com"})

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"


@pytest.mark.unit
async def test_create_url_success_conflict_validation_and_rate_limit() -> None:
    """Verify 201 creation, 409 conflict, 422 validation, and 429 rate-limit headers."""
    app = _build_test_app(rate_limit_enabled=True)
    fake_key = _fake_api_key()

    mock_service = AsyncMock(spec=UrlService)
    now = datetime.now(UTC)
    mock_service.create_short_url = AsyncMock(
        return_value=UrlResponse(
            id=uuid.uuid4(),
            short_code="my-alias",
            short_url="https://sho.rt/my-alias",
            original_url="https://example.com/target",
            is_custom_alias=True,
            is_active=True,
            expires_at=now + timedelta(hours=1),
            click_count=0,
            created_at=now,
            updated_at=now,
        )
    )

    mock_script = AsyncMock(
        side_effect=[
            [1, 1, 0],  # 1st request allowed
            [1, 2, 0],  # 2nd request allowed
            [0, 2, 42_000],  # 3rd request blocked (42s retry)
        ]
    )
    mock_redis = AsyncMock()
    mock_redis.register_script = MagicMock(return_value=mock_script)

    app.dependency_overrides[require_api_key] = lambda: fake_key
    app.dependency_overrides[get_url_service] = lambda: mock_service
    app.dependency_overrides[get_redis] = lambda: mock_redis

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok_resp = await client.post(
            "/api/v1/urls",
            json={
                "original_url": "https://example.com/target",
                "custom_alias": "my-alias",
                "ttl_seconds": 3600,
            },
        )
        assert ok_resp.status_code == 201
        assert ok_resp.json()["short_code"] == "my-alias"
        assert ok_resp.headers["X-RateLimit-Limit"] == "2"
        assert ok_resp.headers["X-RateLimit-Remaining"] == "1"

        # Invalid payload (both expires_at and ttl_seconds) returns 422
        bad_resp = await client.post(
            "/api/v1/urls",
            json={
                "original_url": "https://example.com/target",
                "ttl_seconds": 60,
                "expires_at": (now + timedelta(hours=1)).isoformat(),
            },
        )
        assert bad_resp.status_code == 422

        # 3rd rate-limited request returns 429 with Retry-After
        limited_resp = await client.post(
            "/api/v1/urls",
            json={"original_url": "https://example.com/target"},
        )
        assert limited_resp.status_code == 429
        assert limited_resp.headers["Retry-After"] == "42"
        assert limited_resp.json()["error"]["code"] == "rate_limit_exceeded"

    # Conflict error returns 409
    app_conflict = _build_test_app(rate_limit_enabled=False)
    conflict_service = AsyncMock(spec=UrlService)
    conflict_service.create_short_url = AsyncMock(
        side_effect=ConflictError("Custom alias already exists.")
    )
    app_conflict.dependency_overrides[require_api_key] = lambda: fake_key
    app_conflict.dependency_overrides[get_url_service] = lambda: conflict_service
    app_conflict.dependency_overrides[get_redis] = lambda: mock_redis

    async with AsyncClient(
        transport=ASGITransport(app=app_conflict),
        base_url="http://test",
    ) as client:
        conflict_resp = await client.post(
            "/api/v1/urls",
            json={"original_url": "https://example.com", "custom_alias": "dup"},
        )
        assert conflict_resp.status_code == 409
        assert conflict_resp.json()["error"]["code"] == "conflict"


@pytest.mark.unit
async def test_redirect_endpoint_302_301_404_and_410() -> None:
    """Verify GET /{short_code} handles 302, 301, 404, and 410 Gone responses."""
    app_302 = _build_test_app(redirect_status_code=302)
    mock_service = AsyncMock(spec=UrlService)
    mock_service.resolve_short_url = AsyncMock(
        return_value=UrlCacheEntry(
            url_id=uuid.uuid4(),
            original_url="https://target.example/landing",
            is_active=True,
            expires_at=None,
        )
    )
    mock_click_stream = AsyncMock(spec=ClickStreamService)
    app_302.dependency_overrides[get_url_service] = lambda: mock_service
    app_302.dependency_overrides[get_click_stream_service] = lambda: mock_click_stream

    async with AsyncClient(transport=ASGITransport(app=app_302), base_url="http://test") as client:
        r302 = await client.get("/abc123", follow_redirects=False)
        assert r302.status_code == 302
        assert r302.headers["Location"] == "https://target.example/landing"
        assert r302.headers["Cache-Control"] == "no-store"
        mock_click_stream.publish.assert_awaited_once()

        mock_service.resolve_short_url = AsyncMock(side_effect=NotFoundError("Missing"))
        r404 = await client.get("/nope", follow_redirects=False)
        assert r404.status_code == 404

        mock_service.resolve_short_url = AsyncMock(side_effect=GoneError("Expired"))
        r410 = await client.get("/old", follow_redirects=False)
        assert r410.status_code == 410
        assert r410.json()["error"]["code"] == "link_expired"

    # Verify 301 Permanent Redirect config
    app_301 = _build_test_app(redirect_status_code=301)
    mock_service_301 = AsyncMock(spec=UrlService)
    mock_service_301.resolve_short_url = AsyncMock(
        return_value=UrlCacheEntry(
            url_id=uuid.uuid4(),
            original_url="https://target.example/perm",
            is_active=True,
            expires_at=None,
        )
    )
    app_301.dependency_overrides[get_url_service] = lambda: mock_service_301
    app_301.dependency_overrides[get_click_stream_service] = lambda: mock_click_stream

    async with AsyncClient(transport=ASGITransport(app=app_301), base_url="http://test") as client:
        r301 = await client.get("/perm", follow_redirects=False)
        assert r301.status_code == 301
        assert r301.headers["Location"] == "https://target.example/perm"
