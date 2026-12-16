"""Reproducible API walkthrough script for generating real request/response examples.

Run against a live stack (`make up`):
    python docs/demo_requests.py --base-url http://localhost:8000

Run standalone against the in-process FastAPI app (no external DB/Redis needed):
    python docs/demo_requests.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.api.dependencies import (
    get_analytics_service,
    get_click_stream_service,
    get_db_session,
    get_redis,
    get_url_service,
    require_api_key,
)
from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.main import create_app
from app.models.api_key import ApiKey
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    AnalyticsSummary,
    BreakdownItem,
    TimeSeriesPoint,
)
from app.schemas.url import UrlCacheEntry, UrlCreateRequest, UrlResponse
from httpx import ASGITransport, AsyncClient


class _InMemoryDemoBackend:
    """Minimal stateful in-memory backend so demo_requests.py runs standalone."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.urls: dict[str, UrlResponse] = {}
        self.clicks: dict[str, int] = {}

    async def create_short_url(
        self, payload: UrlCreateRequest, *, api_key_id: uuid.UUID | None
    ) -> UrlResponse:
        _ = api_key_id
        now = datetime.now(UTC)
        code = payload.custom_alias or "1A2B3C"
        expires_at = (
            payload.expires_at
            if payload.expires_at is not None
            else (now + timedelta(seconds=payload.ttl_seconds) if payload.ttl_seconds else None)
        )
        record = UrlResponse(
            id=uuid.UUID("11111111-2222-3333-4444-555555555555"),
            short_code=code,
            short_url=f"{self.base_url}/{code}",
            original_url=payload.original_url,
            is_custom_alias=payload.custom_alias is not None,
            is_active=True,
            expires_at=expires_at,
            click_count=0,
            created_at=now,
            updated_at=now,
        )
        self.urls[code] = record
        self.clicks[code] = 0
        return record

    async def resolve_short_url(self, short_code: str) -> UrlCacheEntry:
        record = self.urls.get(short_code)
        if record is None:
            raise NotFoundError("Short URL not found.", details={"short_code": short_code})
        self.clicks[short_code] = self.clicks.get(short_code, 0) + 1
        return UrlCacheEntry(
            url_id=record.id,
            original_url=record.original_url,
            is_active=record.is_active,
            expires_at=record.expires_at,
        )

    async def delete_url(self, short_code: str, *, api_key_id: uuid.UUID) -> None:
        _ = api_key_id
        if short_code not in self.urls:
            raise NotFoundError("Short URL not found.", details={"short_code": short_code})
        del self.urls[short_code]

    async def get_overview(self, *, short_code: str, **_: Any) -> AnalyticsOverviewResponse:
        if short_code not in self.urls:
            raise NotFoundError("Short URL not found.", details={"short_code": short_code})
        now = datetime.now(UTC)
        total = self.clicks.get(short_code, 0)
        return AnalyticsOverviewResponse(
            summary=AnalyticsSummary(
                short_code=short_code,
                total_clicks=total,
                unique_visitors=1 if total else 0,
                first_click_at=now if total else None,
                last_click_at=now if total else None,
            ),
            granularity="hour",
            time_series=[
                TimeSeriesPoint(bucket=now.replace(minute=0, second=0, microsecond=0), clicks=total)
            ],
            top_referrers=[BreakdownItem(label="Direct", clicks=total)],
            devices=[BreakdownItem(label="bot", clicks=total)],
            browsers=[BreakdownItem(label="curl", clicks=total)],
            operating_systems=[BreakdownItem(label="unknown", clicks=total)],
            countries=[BreakdownItem(label="US", clicks=total)],
        )


class _DummyDb:
    async def execute(self, *_: Any, **__: Any) -> int:
        return 1


class _DummyRedis:
    def __init__(self) -> None:
        self._count = 0

    async def ping(self) -> bool:
        return True

    def register_script(self, _script: str) -> Any:
        async def _eval(**_: Any) -> list[int]:
            self._count += 1
            return [1, self._count, 0]

        return _eval


class _DummyClickStream:
    async def publish(self, *_: Any, **__: Any) -> None:
        return None


def _build_in_process_client() -> AsyncClient:
    settings = Settings(app_env="test", log_format="console", base_url="http://localhost:8000")
    app = create_app(settings=settings)
    logging.disable(logging.CRITICAL)
    backend = _InMemoryDemoBackend(base_url=settings.base_url)
    demo_key = ApiKey(
        id=uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
        name="demo",
        key_prefix="dev-local",
        key_hash="0" * 64,
        is_active=True,
        created_at=datetime.now(UTC),
    )

    app.dependency_overrides[get_db_session] = lambda: _DummyDb()
    app.dependency_overrides[get_redis] = lambda: _DummyRedis()
    app.dependency_overrides[require_api_key] = lambda: demo_key
    app.dependency_overrides[get_url_service] = lambda: backend
    app.dependency_overrides[get_analytics_service] = lambda: backend
    app.dependency_overrides[get_click_stream_service] = lambda: _DummyClickStream()

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8000")


def _print_step(
    title: str, status: int, body: Any = None, headers: dict[str, str] | None = None
) -> None:
    print(f"=== {title} ===")
    print(f"HTTP {status}")
    if headers:
        for k, v in headers.items():
            print(f"{k}: {v}")
    if body is not None:
        print(json.dumps(body, indent=2))
    print()


async def run_demo(base_url: str | None, api_key: str) -> None:
    """Execute end-to-end sample API calls and print formatted outputs."""
    client = AsyncClient(base_url=base_url.rstrip("/")) if base_url else _build_in_process_client()
    auth_headers = {"X-API-Key": api_key}

    async with client:
        ready = await client.get("/health/ready")
        _print_step("1. Readiness Check (GET /health/ready)", ready.status_code, ready.json())

        created = await client.post(
            "/api/v1/urls",
            headers=auth_headers,
            json={
                "original_url": "https://docs.python.org/3.12/",
                "custom_alias": "py312",
                "ttl_seconds": 3600,
            },
        )
        _print_step("2. Create Short URL (POST /api/v1/urls)", created.status_code, created.json())

        redirect = await client.get(
            "/py312",
            follow_redirects=False,
            headers={"User-Agent": "curl/8.5.0", "CF-IPCountry": "US"},
        )
        _print_step(
            "3. Public Redirect Hot Path (GET /py312)",
            redirect.status_code,
            headers={
                "Location": redirect.headers.get("Location", ""),
                "Cache-Control": redirect.headers.get("Cache-Control", ""),
            },
        )

        analytics = await client.get(
            "/api/v1/urls/py312/analytics?granularity=hour",
            headers=auth_headers,
        )
        _print_step(
            "4. Analytics Overview (GET /api/v1/urls/py312/analytics?granularity=hour)",
            analytics.status_code,
            analytics.json(),
        )

        deleted = await client.delete("/api/v1/urls/py312", headers=auth_headers)
        _print_step("5. Soft Delete (DELETE /api/v1/urls/py312)", deleted.status_code)


def main() -> None:
    """CLI entrypoint for reproducible API demo."""
    parser = argparse.ArgumentParser(description="Run reproducible URL Shortener API demo.")
    parser.add_argument(
        "--base-url",
        default=None,
        help=(
            "Optional live server base URL (e.g. http://localhost:8000). "
            "Defaults to in-process ASGI."
        ),
    )
    parser.add_argument(
        "--api-key",
        default="dev-local-api-key-1234567890",
        help="API key sent in X-API-Key header.",
    )
    args = parser.parse_args()
    asyncio.run(run_demo(args.base_url, args.api_key))


if __name__ == "__main__":
    main()
