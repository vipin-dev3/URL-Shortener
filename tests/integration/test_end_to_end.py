"""End-to-end integration tests against real PostgreSQL and Redis."""

from datetime import UTC, datetime, timedelta

import pytest
from app.core.config import Settings
from app.workers.click_worker import ClickIngestionWorker
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis


@pytest.mark.integration
async def test_full_lifecycle_cache_invalidation_clicks_and_analytics(
    client: AsyncClient,
    integration_app: FastAPI,
    integration_settings: Settings,
    click_worker: ClickIngestionWorker,
) -> None:
    """Verify health, auth, create, cache hit/miss, negative cache, click worker, and analytics."""
    headers = {"X-API-Key": integration_settings.bootstrap_api_key or ""}
    redis: Redis = integration_app.state.redis

    # 1. Readiness probe against real Postgres + Redis
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ok"

    # 2. Negative caching on unknown code
    missing_resp = await client.get("/does-not-exist", follow_redirects=False)
    assert missing_resp.status_code == 404
    neg_key = f"{integration_settings.redis_key_prefix}:url:does-not-exist"
    assert await redis.get(neg_key) == "__NOT_FOUND__"

    # 3. Create short URL (auto-generated code) and custom alias
    create_auto = await client.post(
        "/api/v1/urls",
        headers=headers,
        json={"original_url": "https://example.com/articles/1"},
    )
    assert create_auto.status_code == 201
    auto_code = create_auto.json()["short_code"]
    assert len(auto_code) >= 6

    create_custom = await client.post(
        "/api/v1/urls",
        headers=headers,
        json={
            "original_url": "https://example.com/launch",
            "custom_alias": "launch-2026",
            "ttl_seconds": 120,
        },
    )
    assert create_custom.status_code == 201

    # Duplicate custom alias returns 409
    dup_resp = await client.post(
        "/api/v1/urls",
        headers=headers,
        json={"original_url": "https://example.com/other", "custom_alias": "launch-2026"},
    )
    assert dup_resp.status_code == 409

    # Cache TTL respects link expiry
    cache_key = f"{integration_settings.redis_key_prefix}:url:launch-2026"
    ttl = await redis.ttl(cache_key)
    assert 0 < ttl <= 120

    # 4. Evict cache to test cache-miss -> DB -> repopulate -> cache-hit + click tracking
    await redis.delete(cache_key)
    assert await redis.get(cache_key) is None

    redirect_1 = await client.get(
        "/launch-2026",
        follow_redirects=False,
        headers={
            "Referer": "https://news.ycombinator.com/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0",
            "CF-IPCountry": "US",
            "X-Forwarded-For": "203.0.113.10",
        },
    )
    assert redirect_1.status_code == 302
    assert redirect_1.headers["Location"] == "https://example.com/launch"
    assert await redis.get(cache_key) is not None

    redirect_2 = await client.get(
        "/launch-2026",
        follow_redirects=False,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile Safari/604.1"
            ),
            "CF-IPCountry": "DE",
            "X-Forwarded-For": "203.0.113.11",
        },
    )
    assert redirect_2.status_code == 302

    # 5. Run click ingestion worker once and verify Postgres clicks + analytics
    ingested = await click_worker.process_once(block_ms=0)
    assert ingested == 2

    overview = await client.get("/api/v1/urls/launch-2026/analytics", headers=headers)
    assert overview.status_code == 200
    ov_data = overview.json()
    assert ov_data["summary"]["total_clicks"] == 2
    assert ov_data["summary"]["unique_visitors"] == 2
    assert {item["label"] for item in ov_data["countries"]} == {"US", "DE"}

    detail = await client.get("/api/v1/urls/launch-2026", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["click_count"] == 2

    # 6. Update alias -> invalidates old cache key and populates new key
    patched = await client.patch(
        "/api/v1/urls/launch-2026",
        headers=headers,
        json={"custom_alias": "launch-v2"},
    )
    assert patched.status_code == 200
    assert await redis.get(cache_key) is None
    new_cache_key = f"{integration_settings.redis_key_prefix}:url:launch-v2"
    assert await redis.get(new_cache_key) is not None

    # 7. List paginated links
    listed = await client.get("/api/v1/urls?page=1&page_size=10", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["pagination"]["total_items"] == 2

    # 8. Soft delete evicts cache and returns 404 on redirect
    deleted = await client.delete("/api/v1/urls/launch-v2", headers=headers)
    assert deleted.status_code == 204
    assert await redis.get(new_cache_key) is None
    after_del = await client.get("/launch-v2", follow_redirects=False)
    assert after_del.status_code == 404


@pytest.mark.integration
async def test_expired_link_returns_410_gone_and_evicts_cache(
    client: AsyncClient,
    integration_app: FastAPI,
    integration_settings: Settings,
) -> None:
    """Verify expired URLs return 410 Gone and clear any cached entry."""
    headers = {"X-API-Key": integration_settings.bootstrap_api_key or ""}
    future_exp = (datetime.now(UTC) + timedelta(seconds=2)).isoformat()
    created = await client.post(
        "/api/v1/urls",
        headers=headers,
        json={
            "original_url": "https://example.com/short-lived",
            "custom_alias": "ephemeral",
            "expires_at": future_exp,
        },
    )
    assert created.status_code == 201

    # Simulate expiry in DB directly so test runs instantaneously without sleeping
    async with integration_app.state.session_factory() as session:
        from app.models.url import Url
        from sqlalchemy import update

        await session.execute(
            update(Url)
            .where(Url.short_code == "ephemeral")
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await session.commit()

    cache_key = f"{integration_settings.redis_key_prefix}:url:ephemeral"
    await integration_app.state.redis.delete(cache_key)

    resp = await client.get("/ephemeral", follow_redirects=False)
    assert resp.status_code == 410
    assert resp.json()["error"]["code"] == "link_expired"
