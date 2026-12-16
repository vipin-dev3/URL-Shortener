"""Repository for shortened URL persistence, sequence allocation, and queries."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.url import Url, short_code_seq


class UrlRepository:
    """Data access layer for `urls` table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_sequence_id(self) -> int:
        """Fetch the next monotonically increasing value from `short_code_seq`."""
        value = await self._session.execute(select(short_code_seq.next_value()))
        return int(value.scalar_one())

    async def get_by_short_code(
        self,
        short_code: str,
        *,
        include_deleted: bool = False,
    ) -> Url | None:
        """Retrieve a URL record by short_code."""
        stmt = select(Url).where(Url.short_code == short_code)
        if not include_deleted:
            stmt = stmt.where(Url.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def short_code_exists(self, short_code: str) -> bool:
        """Check whether a short_code is already taken (including soft-deleted records)."""
        stmt = select(Url.id).where(Url.short_code == short_code).limit(1)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def create(
        self,
        *,
        short_code: str,
        original_url: str,
        is_custom_alias: bool,
        expires_at: datetime | None,
        api_key_id: uuid.UUID | None,
    ) -> Url:
        """Insert and commit a new Url row."""
        url = Url(
            short_code=short_code,
            original_url=original_url,
            is_custom_alias=is_custom_alias,
            expires_at=expires_at,
            api_key_id=api_key_id,
        )
        self._session.add(url)
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            raise
        await self._session.refresh(url)
        return url

    async def list_paginated(
        self,
        *,
        api_key_id: uuid.UUID | None = None,
        is_active: bool | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Url], int]:
        """Return paginated non-deleted URLs and total count."""
        base_stmt = select(Url).where(Url.deleted_at.is_(None))
        if api_key_id is not None:
            base_stmt = base_stmt.where(Url.api_key_id == api_key_id)
        if is_active is not None:
            base_stmt = base_stmt.where(Url.is_active.is_(is_active))
        if search:
            pattern = f"%{search}%"
            base_stmt = base_stmt.where(
                Url.short_code.ilike(pattern) | Url.original_url.ilike(pattern)
            )

        count_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int((await self._session.execute(count_stmt)).scalar_one())

        items_stmt = (
            base_stmt.order_by(Url.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(items_stmt)).scalars().all()
        return list(rows), total

    async def save(self, url: Url) -> Url:
        """Persist mutations to an existing Url entity."""
        url.updated_at = datetime.now(UTC)
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            raise
        await self._session.refresh(url)
        return url

    async def soft_delete(self, url: Url) -> Url:
        """Mark a Url as soft-deleted and inactive."""
        now = datetime.now(UTC)
        url.deleted_at = now
        url.is_active = False
        url.updated_at = now
        await self._session.commit()
        await self._session.refresh(url)
        return url
