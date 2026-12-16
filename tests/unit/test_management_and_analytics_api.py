"""Unit tests for link management and analytics endpoints."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from app.api.dependencies import get_analytics_service, get_url_service, require_api_key
from app.core.config import Settings
from app.core.exceptions import ForbiddenError, ValidationError
from app.main import create_app
from app.models.api_key import ApiKey
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    AnalyticsSummary,
    BreakdownItem,
    DeviceBreakdownResponse,
    GeoBreakdownResponse,
    ReferrerBreakdownResponse,
    TimeSeriesPoint,
    TimeSeriesResponse,
)
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.url import UrlResponse
from app.services.analytics import AnalyticsService
from app.services.url import UrlService
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


def _fake_api_key() -> ApiKey:
    return ApiKey(
        id=uuid.uuid4(),
        name="mgmt-test",
        key_prefix="mgmt-prefix",
        key_hash="b" * 64,
        is_active=True,
        rate_limit_per_min=None,
        created_at=datetime.now(UTC),
    )


def _sample_url_response(short_code: str = "demo12") -> UrlResponse:
    now = datetime.now(UTC)
    return UrlResponse(
        id=uuid.uuid4(),
        short_code=short_code,
        short_url=f"https://sho.rt/{short_code}",
        original_url="https://example.com/page",
        is_custom_alias=False,
        is_active=True,
        expires_at=None,
        click_count=5,
        created_at=now,
        updated_at=now,
    )


def _make_app() -> FastAPI:
    return create_app(Settings(app_env="test", log_format="console", base_url="https://sho.rt"))


@pytest.mark.unit
async def test_management_endpoints_list_get_patch_delete() -> None:
    """Verify paginated list, details, partial update, soft delete, and 403 ownership."""
    app = _make_app()
    fake_key = _fake_api_key()
    mock_url_service = AsyncMock(spec=UrlService)
    sample = _sample_url_response()

    mock_url_service.list_urls = AsyncMock(
        return_value=PaginatedResponse(
            items=[sample],
            pagination=PaginationMeta(page=1, page_size=20, total_items=1, total_pages=1),
        )
    )
    mock_url_service.get_url_details = AsyncMock(return_value=sample)
    mock_url_service.update_url = AsyncMock(return_value=_sample_url_response(short_code="renamed"))
    mock_url_service.delete_url = AsyncMock(return_value=None)

    app.dependency_overrides[require_api_key] = lambda: fake_key
    app.dependency_overrides[get_url_service] = lambda: mock_url_service

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        list_resp = await client.get("/api/v1/urls?page=1&page_size=20&is_active=true")
        assert list_resp.status_code == 200
        assert len(list_resp.json()["items"]) == 1
        assert list_resp.json()["pagination"]["total_items"] == 1

        detail_resp = await client.get("/api/v1/urls/demo12")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["short_code"] == "demo12"

        patch_resp = await client.patch(
            "/api/v1/urls/demo12",
            json={"custom_alias": "renamed", "is_active": False},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["short_code"] == "renamed"

        del_resp = await client.delete("/api/v1/urls/demo12")
        assert del_resp.status_code == 204

        mock_url_service.get_url_details = AsyncMock(side_effect=ForbiddenError("Not owner"))
        forbidden_resp = await client.get("/api/v1/urls/other")
        assert forbidden_resp.status_code == 403


@pytest.mark.unit
async def test_analytics_endpoints_return_expected_payloads() -> None:
    """Verify overview, timeseries, referrers, devices, geo, and validation errors."""
    app = _make_app()
    fake_key = _fake_api_key()
    mock_analytics = AsyncMock(spec=AnalyticsService)
    now = datetime.now(UTC)

    mock_analytics.get_overview = AsyncMock(
        return_value=AnalyticsOverviewResponse(
            summary=AnalyticsSummary(
                short_code="demo12",
                total_clicks=10,
                unique_visitors=4,
                first_click_at=now,
                last_click_at=now,
            ),
            granularity="day",
            time_series=[TimeSeriesPoint(bucket=now, clicks=10)],
            top_referrers=[BreakdownItem(label="https://news.ycombinator.com", clicks=6)],
            devices=[BreakdownItem(label="desktop", clicks=8)],
            browsers=[BreakdownItem(label="Chrome", clicks=7)],
            operating_systems=[BreakdownItem(label="Linux", clicks=5)],
            countries=[BreakdownItem(label="US", clicks=9)],
        )
    )
    mock_analytics.get_time_series = AsyncMock(
        return_value=TimeSeriesResponse(
            short_code="demo12",
            granularity="hour",
            points=[TimeSeriesPoint(bucket=now, clicks=10)],
        )
    )
    mock_analytics.get_referrers = AsyncMock(
        return_value=ReferrerBreakdownResponse(
            short_code="demo12",
            referrers=[BreakdownItem(label="Direct", clicks=4)],
        )
    )
    mock_analytics.get_devices = AsyncMock(
        return_value=DeviceBreakdownResponse(
            short_code="demo12",
            devices=[BreakdownItem(label="mobile", clicks=2)],
            browsers=[BreakdownItem(label="Safari", clicks=2)],
            operating_systems=[BreakdownItem(label="iOS", clicks=2)],
        )
    )
    mock_analytics.get_geo = AsyncMock(
        return_value=GeoBreakdownResponse(
            short_code="demo12",
            countries=[BreakdownItem(label="DE", clicks=3)],
        )
    )

    app.dependency_overrides[require_api_key] = lambda: fake_key
    app.dependency_overrides[get_analytics_service] = lambda: mock_analytics

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_overview = await client.get("/api/v1/urls/demo12/analytics?granularity=day")
        assert r_overview.status_code == 200
        assert r_overview.json()["summary"]["total_clicks"] == 10

        r_ts = await client.get("/api/v1/urls/demo12/analytics/timeseries?granularity=hour")
        assert r_ts.status_code == 200
        assert r_ts.json()["granularity"] == "hour"

        r_ref = await client.get("/api/v1/urls/demo12/analytics/referrers")
        assert r_ref.status_code == 200
        assert r_ref.json()["referrers"][0]["label"] == "Direct"

        r_dev = await client.get("/api/v1/urls/demo12/analytics/devices")
        assert r_dev.status_code == 200
        assert r_dev.json()["devices"][0]["label"] == "mobile"

        r_geo = await client.get("/api/v1/urls/demo12/analytics/geo")
        assert r_geo.status_code == 200
        assert r_geo.json()["countries"][0]["label"] == "DE"

        mock_analytics.get_overview = AsyncMock(
            side_effect=ValidationError("'start_date' must be earlier than or equal to 'end_date'.")
        )
        r_bad_dates = await client.get("/api/v1/urls/demo12/analytics")
        assert r_bad_dates.status_code == 422
