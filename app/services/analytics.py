"""Analytics query service with ownership checks and date-range validation."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from app.core.exceptions import ValidationError
from app.repositories.click import ClickRepository
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    AnalyticsSummary,
    DeviceBreakdownResponse,
    GeoBreakdownResponse,
    ReferrerBreakdownResponse,
    TimeSeriesResponse,
)
from app.services.url import UrlService


class AnalyticsService:
    """Computes click analytics for owned short URLs."""

    def __init__(self, click_repo: ClickRepository, url_service: UrlService) -> None:
        self._click_repo = click_repo
        self._url_service = url_service

    @staticmethod
    def _normalize_date_range(
        start_date: datetime | None,
        end_date: datetime | None,
    ) -> tuple[datetime | None, datetime | None]:
        norm_start = (
            start_date.replace(tzinfo=UTC)
            if start_date is not None and start_date.tzinfo is None
            else (start_date.astimezone(UTC) if start_date is not None else None)
        )
        norm_end = (
            end_date.replace(tzinfo=UTC)
            if end_date is not None and end_date.tzinfo is None
            else (end_date.astimezone(UTC) if end_date is not None else None)
        )
        if norm_start is not None and norm_end is not None and norm_start > norm_end:
            raise ValidationError("'start_date' must be earlier than or equal to 'end_date'.")
        return norm_start, norm_end

    async def get_overview(
        self,
        *,
        short_code: str,
        api_key_id: uuid.UUID,
        granularity: Literal["hour", "day"] = "day",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        limit: int = 10,
    ) -> AnalyticsOverviewResponse:
        """Return full analytics overview for a short URL."""
        url = await self._url_service.get_owned_url(short_code, api_key_id=api_key_id)
        norm_start, norm_end = self._normalize_date_range(start_date, end_date)

        summary_data = await self._click_repo.get_summary(
            url_id=url.id, start_date=norm_start, end_date=norm_end
        )
        time_series = await self._click_repo.get_time_series(
            url_id=url.id,
            granularity=granularity,
            start_date=norm_start,
            end_date=norm_end,
        )
        top_referrers = await self._click_repo.get_top_referrers(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        devices = await self._click_repo.get_device_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        browsers = await self._click_repo.get_browser_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        operating_systems = await self._click_repo.get_os_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        countries = await self._click_repo.get_geo_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )

        return AnalyticsOverviewResponse(
            summary=AnalyticsSummary(
                short_code=url.short_code,
                total_clicks=summary_data.total_clicks,
                unique_visitors=summary_data.unique_visitors,
                first_click_at=summary_data.first_click_at,
                last_click_at=summary_data.last_click_at,
            ),
            granularity=granularity,
            time_series=time_series,
            top_referrers=top_referrers,
            devices=devices,
            browsers=browsers,
            operating_systems=operating_systems,
            countries=countries,
        )

    async def get_time_series(
        self,
        *,
        short_code: str,
        api_key_id: uuid.UUID,
        granularity: Literal["hour", "day"] = "day",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> TimeSeriesResponse:
        """Return hourly or daily click time series."""
        url = await self._url_service.get_owned_url(short_code, api_key_id=api_key_id)
        norm_start, norm_end = self._normalize_date_range(start_date, end_date)
        points = await self._click_repo.get_time_series(
            url_id=url.id,
            granularity=granularity,
            start_date=norm_start,
            end_date=norm_end,
        )
        return TimeSeriesResponse(short_code=url.short_code, granularity=granularity, points=points)

    async def get_referrers(
        self,
        *,
        short_code: str,
        api_key_id: uuid.UUID,
        limit: int = 10,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> ReferrerBreakdownResponse:
        """Return top referrer breakdown."""
        url = await self._url_service.get_owned_url(short_code, api_key_id=api_key_id)
        norm_start, norm_end = self._normalize_date_range(start_date, end_date)
        referrers = await self._click_repo.get_top_referrers(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        return ReferrerBreakdownResponse(short_code=url.short_code, referrers=referrers)

    async def get_devices(
        self,
        *,
        short_code: str,
        api_key_id: uuid.UUID,
        limit: int = 10,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> DeviceBreakdownResponse:
        """Return device, browser, and OS breakdowns."""
        url = await self._url_service.get_owned_url(short_code, api_key_id=api_key_id)
        norm_start, norm_end = self._normalize_date_range(start_date, end_date)
        devices = await self._click_repo.get_device_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        browsers = await self._click_repo.get_browser_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        operating_systems = await self._click_repo.get_os_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        return DeviceBreakdownResponse(
            short_code=url.short_code,
            devices=devices,
            browsers=browsers,
            operating_systems=operating_systems,
        )

    async def get_geo(
        self,
        *,
        short_code: str,
        api_key_id: uuid.UUID,
        limit: int = 20,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> GeoBreakdownResponse:
        """Return country/geo breakdown."""
        url = await self._url_service.get_owned_url(short_code, api_key_id=api_key_id)
        norm_start, norm_end = self._normalize_date_range(start_date, end_date)
        countries = await self._click_repo.get_geo_breakdown(
            url_id=url.id, limit=limit, start_date=norm_start, end_date=norm_end
        )
        return GeoBreakdownResponse(short_code=url.short_code, countries=countries)
