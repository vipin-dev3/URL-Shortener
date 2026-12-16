"""Business logic service for creating, resolving, updating, and deleting short URLs."""

import asyncio
import math
import random
import uuid
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, GoneError, NotFoundError
from app.core.security import generate_short_code_from_id
from app.core.validators import validate_custom_alias, validate_target_url
from app.models.url import Url
from app.repositories.url import UrlRepository
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.url import UrlCacheEntry, UrlCreateRequest, UrlResponse, UrlUpdateRequest
from app.services.cache import UrlCacheService

_STAMPEDE_WAIT_ATTEMPTS = 3
_STAMPEDE_BASE_SLEEP_SEC = 0.02
_MAX_CODE_GENERATION_ATTEMPTS = 5


class UrlService:
    """Orchestrates URL shortening, hot-path resolution, and lifecycle management."""

    def __init__(
        self,
        repo: UrlRepository,
        cache: UrlCacheService,
        settings: Settings,
    ) -> None:
        self._repo = repo
        self._cache = cache
        self._settings = settings

    def to_response(self, url: Url) -> UrlResponse:
        """Map a Url ORM entity into a public UrlResponse schema."""
        return UrlResponse(
            id=url.id,
            short_code=url.short_code,
            short_url=f"{self._settings.base_url}/{url.short_code}",
            original_url=url.original_url,
            is_custom_alias=url.is_custom_alias,
            is_active=url.is_active,
            expires_at=url.expires_at,
            click_count=url.click_count,
            created_at=url.created_at,
            updated_at=url.updated_at,
        )

    @staticmethod
    def _to_cache_entry(url: Url) -> UrlCacheEntry:
        return UrlCacheEntry(
            url_id=url.id,
            original_url=url.original_url,
            is_active=url.is_active,
            expires_at=url.expires_at,
        )

    @staticmethod
    def _ensure_accessible(
        *,
        is_active: bool,
        expires_at: datetime | None,
    ) -> None:
        if not is_active:
            raise GoneError("Short URL is inactive.", code="link_inactive")

        if expires_at is not None:
            normalized = (
                expires_at.replace(tzinfo=UTC)
                if expires_at.tzinfo is None
                else expires_at.astimezone(UTC)
            )
            if normalized <= datetime.now(UTC):
                raise GoneError("Short URL has expired.", code="link_expired")

    async def create_short_url(
        self,
        payload: UrlCreateRequest,
        *,
        api_key_id: uuid.UUID | None,
    ) -> UrlResponse:
        """Validate input, generate or claim short code, persist, and warm cache."""
        validated_url = validate_target_url(payload.original_url, self._settings)
        expires_at = payload.resolve_expires_at()

        if payload.custom_alias is not None:
            short_code = validate_custom_alias(payload.custom_alias, self._settings)
            if await self._repo.short_code_exists(short_code):
                raise ConflictError(
                    f"Custom alias '{short_code}' is already in use.",
                    details={"short_code": short_code},
                )
            try:
                created = await self._repo.create(
                    short_code=short_code,
                    original_url=validated_url,
                    is_custom_alias=True,
                    expires_at=expires_at,
                    api_key_id=api_key_id,
                )
            except IntegrityError as exc:
                raise ConflictError(
                    f"Custom alias '{short_code}' is already in use.",
                    details={"short_code": short_code},
                ) from exc
        else:
            created = await self._create_with_sequence_code(
                original_url=validated_url,
                expires_at=expires_at,
                api_key_id=api_key_id,
            )

        await self._cache.set(created.short_code, self._to_cache_entry(created))
        return self.to_response(created)

    async def _create_with_sequence_code(
        self,
        *,
        original_url: str,
        expires_at: datetime | None,
        api_key_id: uuid.UUID | None,
    ) -> Url:
        for _ in range(_MAX_CODE_GENERATION_ATTEMPTS):
            seq_id = await self._repo.next_sequence_id()
            candidate = generate_short_code_from_id(seq_id)
            if await self._repo.short_code_exists(candidate):
                continue
            try:
                return await self._repo.create(
                    short_code=candidate,
                    original_url=original_url,
                    is_custom_alias=False,
                    expires_at=expires_at,
                    api_key_id=api_key_id,
                )
            except IntegrityError:
                continue

        raise ConflictError("Failed to allocate a unique short code. Please retry.")

    async def _validate_cache_hit(
        self,
        short_code: str,
        cached: UrlCacheEntry,
    ) -> UrlCacheEntry:
        try:
            self._ensure_accessible(is_active=cached.is_active, expires_at=cached.expires_at)
        except GoneError:
            await self._cache.invalidate(short_code)
            raise
        return cached

    async def resolve_short_url(self, short_code: str) -> UrlCacheEntry:
        """Resolve a short code via cache-aside with stampede and negative-cache handling."""
        cached = await self._cache.get(short_code)
        if cached == "NOT_FOUND":
            raise NotFoundError("Short URL not found.", details={"short_code": short_code})
        if isinstance(cached, UrlCacheEntry):
            return await self._validate_cache_hit(short_code, cached)

        lock_token = await self._cache.acquire_lock(short_code)
        if lock_token is None:
            for attempt in range(_STAMPEDE_WAIT_ATTEMPTS):
                jitter = random.uniform(0.5, 1.5)  # noqa: S311
                await asyncio.sleep(_STAMPEDE_BASE_SLEEP_SEC * (attempt + 1) * jitter)
                retried = await self._cache.get(short_code)
                if retried == "NOT_FOUND":
                    raise NotFoundError(
                        "Short URL not found.",
                        details={"short_code": short_code},
                    )
                if isinstance(retried, UrlCacheEntry):
                    return await self._validate_cache_hit(short_code, retried)

        try:
            url = await self._repo.get_by_short_code(short_code)
            if url is None:
                await self._cache.set_negative(short_code)
                raise NotFoundError("Short URL not found.", details={"short_code": short_code})

            try:
                self._ensure_accessible(is_active=url.is_active, expires_at=url.expires_at)
            except GoneError:
                await self._cache.invalidate(short_code)
                raise

            entry = self._to_cache_entry(url)
            await self._cache.set(short_code, entry)
            return entry
        finally:
            if lock_token is not None:
                await self._cache.release_lock(short_code, lock_token)

    async def get_owned_url(
        self,
        short_code: str,
        *,
        api_key_id: uuid.UUID,
    ) -> Url:
        """Fetch a non-deleted URL and verify ownership by the calling API key."""
        url = await self._repo.get_by_short_code(short_code)
        if url is None:
            raise NotFoundError("Short URL not found.", details={"short_code": short_code})
        if url.api_key_id is not None and url.api_key_id != api_key_id:
            raise ForbiddenError("You do not have access to this short URL.")
        return url

    async def get_url_details(
        self,
        short_code: str,
        *,
        api_key_id: uuid.UUID,
    ) -> UrlResponse:
        """Return detailed metadata for an owned short URL."""
        url = await self.get_owned_url(short_code, api_key_id=api_key_id)
        return self.to_response(url)

    async def list_urls(
        self,
        *,
        api_key_id: uuid.UUID,
        is_active: bool | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedResponse[UrlResponse]:
        """List paginated short URLs belonging to the authenticated API key."""
        urls, total = await self._repo.list_paginated(
            api_key_id=api_key_id,
            is_active=is_active,
            search=search,
            page=page,
            page_size=page_size,
        )
        total_pages = math.ceil(total / page_size) if total > 0 else 0
        return PaginatedResponse(
            items=[self.to_response(item) for item in urls],
            pagination=PaginationMeta(
                page=page,
                page_size=page_size,
                total_items=total,
                total_pages=total_pages,
            ),
        )

    async def update_url(
        self,
        short_code: str,
        payload: UrlUpdateRequest,
        *,
        api_key_id: uuid.UUID,
    ) -> UrlResponse:
        """Update alias, expiry, or active status and invalidate affected cache keys."""
        url = await self.get_owned_url(short_code, api_key_id=api_key_id)
        old_code = url.short_code
        codes_to_invalidate = [old_code]

        if payload.custom_alias is not None:
            new_alias = validate_custom_alias(payload.custom_alias, self._settings)
            if new_alias != old_code:
                if await self._repo.short_code_exists(new_alias):
                    raise ConflictError(
                        f"Custom alias '{new_alias}' is already in use.",
                        details={"short_code": new_alias},
                    )
                url.short_code = new_alias
                url.is_custom_alias = True
                codes_to_invalidate.append(new_alias)

        if payload.clear_expiry:
            url.expires_at = None
        elif payload.expires_at is not None:
            url.expires_at = payload.expires_at

        if payload.is_active is not None:
            url.is_active = payload.is_active

        try:
            updated = await self._repo.save(url)
        except IntegrityError as exc:
            raise ConflictError(
                f"Custom alias '{url.short_code}' is already in use.",
                details={"short_code": url.short_code},
            ) from exc

        await self._cache.invalidate(*codes_to_invalidate)
        if updated.is_active:
            await self._cache.set(updated.short_code, self._to_cache_entry(updated))
        return self.to_response(updated)

    async def delete_url(
        self,
        short_code: str,
        *,
        api_key_id: uuid.UUID,
    ) -> None:
        """Soft-delete a short URL and evict it from Redis cache."""
        url = await self.get_owned_url(short_code, api_key_id=api_key_id)
        await self._repo.soft_delete(url)
        await self._cache.invalidate(short_code)
