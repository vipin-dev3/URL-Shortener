"""Pydantic v2 schemas for link click analytics endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AnalyticsSummary(BaseModel):
    """Aggregate click metrics for a short URL within an optional date window."""

    short_code: str
    total_clicks: int = Field(ge=0)
    unique_visitors: int = Field(ge=0)
    first_click_at: datetime | None = None
    last_click_at: datetime | None = None


class TimeSeriesPoint(BaseModel):
    """Single bucket in a click time-series breakdown."""

    bucket: datetime
    clicks: int = Field(ge=0)


class BreakdownItem(BaseModel):
    """Counted category entry (referrer, device, browser, OS, or country)."""

    label: str
    clicks: int = Field(ge=0)


class DeviceBreakdownResponse(BaseModel):
    """Device, browser, and OS click distributions."""

    short_code: str
    devices: list[BreakdownItem]
    browsers: list[BreakdownItem]
    operating_systems: list[BreakdownItem]


class TimeSeriesResponse(BaseModel):
    """Time-series click response."""

    short_code: str
    granularity: Literal["hour", "day"]
    points: list[TimeSeriesPoint]


class ReferrerBreakdownResponse(BaseModel):
    """Top referrers response."""

    short_code: str
    referrers: list[BreakdownItem]


class GeoBreakdownResponse(BaseModel):
    """Country/geo breakdown response."""

    short_code: str
    countries: list[BreakdownItem]


class AnalyticsOverviewResponse(BaseModel):
    """Combined analytics overview for a short URL."""

    summary: AnalyticsSummary
    granularity: Literal["hour", "day"]
    time_series: list[TimeSeriesPoint]
    top_referrers: list[BreakdownItem]
    devices: list[BreakdownItem]
    browsers: list[BreakdownItem]
    operating_systems: list[BreakdownItem]
    countries: list[BreakdownItem]
