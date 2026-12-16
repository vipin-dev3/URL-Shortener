"""Repository for API key lookup, bootstrapping, and usage tracking."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import extract_api_key_prefix, hash_api_key
from app.models.api_key import ApiKey


class ApiKeyRepository:
    """Data access layer for `api_keys` table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active_by_hash(self, key_hash: str) -> ApiKey | None:
        """Fetch an active API key matching the given SHA-256 hash."""
        stmt = select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.is_active.is_(True))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def ensure_key_exists(self, *, raw_key: str, name: str) -> ApiKey:
        """Idempotently ensure a bootstrap API key exists in the database."""
        key_hash = hash_api_key(raw_key)
        existing = await self.get_active_by_hash(key_hash)
        if existing is not None:
            return existing

        api_key = ApiKey(
            name=name,
            key_prefix=extract_api_key_prefix(raw_key),
            key_hash=key_hash,
            is_active=True,
        )
        self._session.add(api_key)
        await self._session.commit()
        await self._session.refresh(api_key)
        return api_key

    async def touch_last_used(self, api_key: ApiKey) -> None:
        """Update the `last_used_at` timestamp for an API key."""
        api_key.last_used_at = datetime.now(UTC)
        await self._session.commit()
