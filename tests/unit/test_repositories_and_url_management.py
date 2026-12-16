"""Unit tests for UrlService management, AnalyticsService, and Repository behaviors."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.url import Url
from app.repositories.click import ClickRepository, ClickSummaryData
from app.schemas.analytics import BreakdownItem, TimeSeriesPoint
from app.schemas.url import UrlUpdateRequest
from app.services.analytics import AnalyticsService
from app.services.cache import UrlCacheService
from app.services.url import UrlService


def _make_url(
    *,
    short_code: str = "demo1",
    api_key_id: uuid.UUID | None = None,
    is_active: bool = True,
    expires_at: datetime | None = None,
) -> Url:
    now = datetime.now(UTC)
    return Url(
        id=uuid.uuid4(),
        short_code=short_code,
        original_url="https://example.com/resource",
        is_custom_alias=False,
        is_active=is_active,
        expires_at=expires_at,
        click_count=3,
        api_key_id=api_key_id,
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )


@pytest.mark.unit
async def test_url_service_management_update_delete_and_list() -> None:
    """Verify UrlService list, details, alias/expiry/active updates, and soft-delete."""
    settings = Settings(base_url="https://sho.rt")
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    repo = AsyncMock()
    cache = AsyncMock(spec=UrlCacheService)
    service = UrlService(repo=repo, cache=cache, settings=settings)

    owned_url = _make_url(short_code="oldcode", api_key_id=owner_id)
    repo.get_by_short_code = AsyncMock(return_value=owned_url)

    # Ownership enforcement
    with pytest.raises(ForbiddenError):
        await service.get_url_details("oldcode", api_key_id=other_id)

    details = await service.get_url_details("oldcode", api_key_id=owner_id)
    assert details.short_code == "oldcode"

    # Paginated list
    repo.list_paginated = AsyncMock(return_value=([owned_url], 1))
    page_result = await service.list_urls(api_key_id=owner_id, page=1, page_size=10)
    assert page_result.pagination.total_items == 1
    assert page_result.pagination.total_pages == 1

    # Alias conflict on update
    repo.short_code_exists = AsyncMock(return_value=True)
    with pytest.raises(ConflictError):
        await service.update_url(
            "oldcode",
            UrlUpdateRequest(custom_alias="taken-alias"),
            api_key_id=owner_id,
        )

    # Successful alias + active update invalidates old & new keys and re-warms if active
    repo.short_code_exists = AsyncMock(return_value=False)
    repo.save = AsyncMock(side_effect=lambda u: u)
    updated = await service.update_url(
        "oldcode",
        UrlUpdateRequest(
            custom_alias="new-alias",
            expires_at=datetime.now(UTC) + timedelta(days=1),
            is_active=True,
        ),
        api_key_id=owner_id,
    )
    assert updated.short_code == "new-alias"
    cache.invalidate.assert_awaited_with("oldcode", "new-alias")
    cache.set.assert_awaited()

    # Deactivating clears cache without re-warming
    cache.set.reset_mock()
    cache.invalidate.reset_mock()
    deactivated = await service.update_url(
        "new-alias",
        UrlUpdateRequest(is_active=False, clear_expiry=True),
        api_key_id=owner_id,
    )
    assert deactivated.is_active is False
    assert deactivated.expires_at is None
    cache.invalidate.assert_awaited_with("new-alias")
    cache.set.assert_not_awaited()

    # Soft delete
    cache.invalidate.reset_mock()
    await service.delete_url("new-alias", api_key_id=owner_id)
    repo.soft_delete.assert_awaited_once_with(owned_url)
    cache.invalidate.assert_awaited_once_with("new-alias")

    # Missing URL raises NotFoundError
    repo.get_by_short_code = AsyncMock(return_value=None)
    with pytest.raises(NotFoundError):
        await service.delete_url("missing", api_key_id=owner_id)


@pytest.mark.unit
async def test_analytics_service_date_validation_and_queries() -> None:
    """Verify AnalyticsService validates date ranges and aggregates ClickRepository outputs."""
    owner_id = uuid.uuid4()
    url = _make_url(short_code="stats1", api_key_id=owner_id)
    url_service = AsyncMock(spec=UrlService)
    url_service.get_owned_url = AsyncMock(return_value=url)

    now = datetime.now(UTC)
    click_repo = AsyncMock(spec=ClickRepository)
    click_repo.get_summary = AsyncMock(
        return_value=ClickSummaryData(
            total_clicks=12,
            unique_visitors=5,
            first_click_at=now - timedelta(days=1),
            last_click_at=now,
        )
    )
    click_repo.get_time_series = AsyncMock(return_value=[TimeSeriesPoint(bucket=now, clicks=12)])
    click_repo.get_top_referrers = AsyncMock(
        return_value=[BreakdownItem(label="Direct", clicks=12)]
    )
    click_repo.get_device_breakdown = AsyncMock(
        return_value=[BreakdownItem(label="desktop", clicks=12)]
    )
    click_repo.get_browser_breakdown = AsyncMock(
        return_value=[BreakdownItem(label="Chrome", clicks=12)]
    )
    click_repo.get_os_breakdown = AsyncMock(
        return_value=[BreakdownItem(label="Windows", clicks=12)]
    )
    click_repo.get_geo_breakdown = AsyncMock(return_value=[BreakdownItem(label="US", clicks=12)])

    analytics = AnalyticsService(click_repo=click_repo, url_service=url_service)

    overview = await analytics.get_overview(
        short_code="stats1",
        api_key_id=owner_id,
        start_date=now - timedelta(days=7),
        end_date=now,
    )
    assert overview.summary.total_clicks == 12
    assert overview.countries[0].label == "US"

    ts = await analytics.get_time_series(short_code="stats1", api_key_id=owner_id)
    assert len(ts.points) == 1

    refs = await analytics.get_referrers(short_code="stats1", api_key_id=owner_id)
    assert refs.referrers[0].label == "Direct"

    devs = await analytics.get_devices(short_code="stats1", api_key_id=owner_id)
    assert devs.browsers[0].label == "Chrome"

    geo = await analytics.get_geo(short_code="stats1", api_key_id=owner_id)
    assert geo.countries[0].label == "US"

    # Invalid date range raises ValidationError
    with pytest.raises(ValidationError):
        await analytics.get_overview(
            short_code="stats1",
            api_key_id=owner_id,
            start_date=now,
            end_date=now - timedelta(days=1),
        )


@pytest.mark.unit
async def test_click_repository_queries_with_mock_session() -> None:
    """Verify ClickRepository executes query statements and maps rows cleanly."""
    session = AsyncMock()
    summary_res = MagicMock()
    now = datetime.now(UTC)
    summary_res.one.return_value = (4, 2, now, now)
    session.execute = AsyncMock(return_value=summary_res)

    repo = ClickRepository(session=session)
    summary = await repo.get_summary(url_id=uuid.uuid4(), start_date=now, end_date=now)
    assert summary.total_clicks == 4
    assert summary.unique_visitors == 2

    rows_res = MagicMock()
    rows_res.all.return_value = [(now, 3)]
    session.execute = AsyncMock(return_value=rows_res)
    ts = await repo.get_time_series(url_id=uuid.uuid4(), granularity="day")
    assert len(ts) == 1 and ts[0].clicks == 3

    breakdown_res = MagicMock()
    breakdown_res.all.return_value = [("Chrome", 3)]
    session.execute = AsyncMock(return_value=breakdown_res)
    browsers = await repo.get_browser_breakdown(url_id=uuid.uuid4())
    assert browsers[0] == BreakdownItem(label="Chrome", clicks=3)
