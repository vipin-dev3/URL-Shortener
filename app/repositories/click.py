"""Repository for bulk click ingestion and SQL analytics aggregations."""

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.models.click import Click
from app.models.url import Url
from app.schemas.analytics import BreakdownItem, TimeSeriesPoint


@dataclass(frozen=True, slots=True)
class ClickRecord:
    """Enriched click row ready for bulk insertion into PostgreSQL."""

    url_id: uuid.UUID
    clicked_at: datetime
    ip_hash: str
    referrer: str | None
    user_agent: str | None
    device_type: str
    browser: str
    os: str
    country: str | None


@dataclass(frozen=True, slots=True)
class ClickSummaryData:
    """Raw aggregate summary metrics returned by ClickRepository."""

    total_clicks: int
    unique_visitors: int
    first_click_at: datetime | None
    last_click_at: datetime | None


class ClickRepository:
    """Data access layer for `clicks` table and analytics queries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def bulk_insert_and_increment(self, records: Sequence[ClickRecord]) -> int:
        """Persist a batch of Click rows and increment Url.click_count atomically."""
        if not records:
            return 0

        click_rows = [
            Click(
                url_id=rec.url_id,
                clicked_at=rec.clicked_at,
                ip_hash=rec.ip_hash,
                referrer=rec.referrer,
                user_agent=rec.user_agent,
                device_type=rec.device_type,
                browser=rec.browser,
                os=rec.os,
                country=rec.country,
            )
            for rec in records
        ]
        self._session.add_all(click_rows)

        counts_by_url = Counter(rec.url_id for rec in records)
        for url_id, delta in counts_by_url.items():
            await self._session.execute(
                update(Url).where(Url.id == url_id).values(click_count=Url.click_count + delta)
            )

        await self._session.commit()
        return len(click_rows)

    @staticmethod
    def _build_date_filters(
        *,
        url_id: uuid.UUID,
        start_date: datetime | None,
        end_date: datetime | None,
    ) -> list[ColumnElement[bool]]:
        clauses: list[ColumnElement[bool]] = [Click.url_id == url_id]
        if start_date is not None:
            clauses.append(Click.clicked_at >= start_date)
        if end_date is not None:
            clauses.append(Click.clicked_at <= end_date)
        return clauses

    async def get_summary(
        self,
        *,
        url_id: uuid.UUID,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> ClickSummaryData:
        """Compute total clicks, unique visitors, and first/last click timestamps."""
        stmt = select(
            func.count(Click.id),
            func.count(func.distinct(Click.ip_hash)),
            func.min(Click.clicked_at),
            func.max(Click.clicked_at),
        ).where(*self._build_date_filters(url_id=url_id, start_date=start_date, end_date=end_date))
        row = (await self._session.execute(stmt)).one()
        return ClickSummaryData(
            total_clicks=int(row[0] or 0),
            unique_visitors=int(row[1] or 0),
            first_click_at=row[2],
            last_click_at=row[3],
        )

    async def get_time_series(
        self,
        *,
        url_id: uuid.UUID,
        granularity: Literal["hour", "day"],
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[TimeSeriesPoint]:
        """Aggregate click counts bucketed by hour or day."""
        bucket_expr = func.date_trunc(granularity, Click.clicked_at).label("bucket")
        count_expr = func.count(Click.id).label("clicks")
        stmt = (
            select(bucket_expr, count_expr)
            .where(
                *self._build_date_filters(url_id=url_id, start_date=start_date, end_date=end_date)
            )
            .group_by(bucket_expr)
            .order_by(bucket_expr.asc())
        )
        rows = (await self._session.execute(stmt)).all()
        return [TimeSeriesPoint(bucket=row[0], clicks=int(row[1])) for row in rows]

    async def _get_grouped_breakdown(
        self,
        *,
        label_expr: ColumnElement[str] | InstrumentedAttribute[str],
        url_id: uuid.UUID,
        limit: int,
        start_date: datetime | None,
        end_date: datetime | None,
    ) -> list[BreakdownItem]:
        count_expr = func.count(Click.id).label("clicks")
        stmt = (
            select(label_expr.label("label"), count_expr)
            .where(
                *self._build_date_filters(url_id=url_id, start_date=start_date, end_date=end_date)
            )
            .group_by(label_expr)
            .order_by(count_expr.desc(), label_expr.asc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [BreakdownItem(label=str(row[0]), clicks=int(row[1])) for row in rows]

    async def get_top_referrers(
        self,
        *,
        url_id: uuid.UUID,
        limit: int = 10,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[BreakdownItem]:
        """Return top referrer sources ordered by click count."""
        return await self._get_grouped_breakdown(
            label_expr=func.coalesce(Click.referrer, "Direct"),
            url_id=url_id,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )

    async def get_device_breakdown(
        self,
        *,
        url_id: uuid.UUID,
        limit: int = 10,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[BreakdownItem]:
        """Return click counts grouped by device_type."""
        return await self._get_grouped_breakdown(
            label_expr=Click.device_type,
            url_id=url_id,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )

    async def get_browser_breakdown(
        self,
        *,
        url_id: uuid.UUID,
        limit: int = 10,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[BreakdownItem]:
        """Return click counts grouped by browser family."""
        return await self._get_grouped_breakdown(
            label_expr=Click.browser,
            url_id=url_id,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )

    async def get_os_breakdown(
        self,
        *,
        url_id: uuid.UUID,
        limit: int = 10,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[BreakdownItem]:
        """Return click counts grouped by operating system family."""
        return await self._get_grouped_breakdown(
            label_expr=Click.os,
            url_id=url_id,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )

    async def get_geo_breakdown(
        self,
        *,
        url_id: uuid.UUID,
        limit: int = 20,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[BreakdownItem]:
        """Return click counts grouped by country code."""
        return await self._get_grouped_breakdown(
            label_expr=func.coalesce(Click.country, "Unknown"),
            url_id=url_id,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )
