"""Click analytics endpoints for shortened URLs."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, status

from app.api.dependencies import AnalyticsServiceDep, ApiKeyDep
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    DeviceBreakdownResponse,
    GeoBreakdownResponse,
    ReferrerBreakdownResponse,
    TimeSeriesResponse,
)
from app.schemas.common import ErrorResponse

router = APIRouter(prefix="/urls/{short_code}/analytics", tags=["Analytics"])


@router.get(
    "",
    response_model=AnalyticsOverviewResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
    },
)
async def get_analytics_overview(
    short_code: str,
    api_key: ApiKeyDep,
    service: AnalyticsServiceDep,
    granularity: Literal["hour", "day"] = Query(default="day"),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=100),
) -> AnalyticsOverviewResponse:
    """Get summary clicks, time series, referrers, devices, and geo breakdown."""
    return await service.get_overview(
        short_code=short_code,
        api_key_id=api_key.id,
        granularity=granularity,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )


@router.get(
    "/timeseries",
    response_model=TimeSeriesResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def get_analytics_timeseries(
    short_code: str,
    api_key: ApiKeyDep,
    service: AnalyticsServiceDep,
    granularity: Literal["hour", "day"] = Query(default="day"),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
) -> TimeSeriesResponse:
    """Get hourly or daily click counts over time."""
    return await service.get_time_series(
        short_code=short_code,
        api_key_id=api_key.id,
        granularity=granularity,
        start_date=start_date,
        end_date=end_date,
    )


@router.get(
    "/referrers",
    response_model=ReferrerBreakdownResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def get_analytics_referrers(
    short_code: str,
    api_key: ApiKeyDep,
    service: AnalyticsServiceDep,
    limit: int = Query(default=10, ge=1, le=100),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
) -> ReferrerBreakdownResponse:
    """Get top referrers for a short URL."""
    return await service.get_referrers(
        short_code=short_code,
        api_key_id=api_key.id,
        limit=limit,
        start_date=start_date,
        end_date=end_date,
    )


@router.get(
    "/devices",
    response_model=DeviceBreakdownResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def get_analytics_devices(
    short_code: str,
    api_key: ApiKeyDep,
    service: AnalyticsServiceDep,
    limit: int = Query(default=10, ge=1, le=100),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
) -> DeviceBreakdownResponse:
    """Get device type, browser, and OS breakdowns for a short URL."""
    return await service.get_devices(
        short_code=short_code,
        api_key_id=api_key.id,
        limit=limit,
        start_date=start_date,
        end_date=end_date,
    )


@router.get(
    "/geo",
    response_model=GeoBreakdownResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def get_analytics_geo(
    short_code: str,
    api_key: ApiKeyDep,
    service: AnalyticsServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
) -> GeoBreakdownResponse:
    """Get geographic country breakdown for a short URL."""
    return await service.get_geo(
        short_code=short_code,
        api_key_id=api_key.id,
        limit=limit,
        start_date=start_date,
        end_date=end_date,
    )
