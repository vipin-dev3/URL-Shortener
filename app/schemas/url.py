"""Pydantic v2 schemas for URL creation, updates, responses, and Redis cache entries."""

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UrlCreateRequest(BaseModel):
    """Payload for creating a shortened URL."""

    original_url: str = Field(..., min_length=1, max_length=8192)
    custom_alias: str | None = Field(default=None, min_length=1, max_length=64)
    expires_at: datetime | None = None
    ttl_seconds: int | None = Field(default=None, ge=1, le=315_360_000)

    @model_validator(mode="after")
    def validate_expiration(self) -> "UrlCreateRequest":
        """Ensure expires_at and ttl_seconds are mutually exclusive and in the future."""
        if self.expires_at is not None and self.ttl_seconds is not None:
            raise ValueError("Provide either 'expires_at' or 'ttl_seconds', not both.")

        now = datetime.now(UTC)
        if self.expires_at is not None:
            normalized = (
                self.expires_at.replace(tzinfo=UTC)
                if self.expires_at.tzinfo is None
                else self.expires_at.astimezone(UTC)
            )
            if normalized <= now:
                raise ValueError("'expires_at' must be in the future.")
            self.expires_at = normalized

        return self

    def resolve_expires_at(self) -> datetime | None:
        """Compute UTC expiration timestamp from either expires_at or ttl_seconds."""
        if self.expires_at is not None:
            return self.expires_at
        if self.ttl_seconds is not None:
            return datetime.now(UTC) + timedelta(seconds=self.ttl_seconds)
        return None


class UrlUpdateRequest(BaseModel):
    """Payload for updating a shortened URL's alias, expiry, or active status."""

    custom_alias: str | None = Field(default=None, min_length=1, max_length=64)
    expires_at: datetime | None = None
    clear_expiry: bool = False
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_update_fields(self) -> "UrlUpdateRequest":
        """Validate expiration update semantics."""
        if self.expires_at is not None and self.clear_expiry:
            raise ValueError("Provide either 'expires_at' or 'clear_expiry=true', not both.")

        if self.expires_at is not None:
            normalized = (
                self.expires_at.replace(tzinfo=UTC)
                if self.expires_at.tzinfo is None
                else self.expires_at.astimezone(UTC)
            )
            if normalized <= datetime.now(UTC):
                raise ValueError("'expires_at' must be in the future.")
            self.expires_at = normalized

        return self


class UrlResponse(BaseModel):
    """Public representation of a shortened URL."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    short_code: str
    short_url: str
    original_url: str
    is_custom_alias: bool
    is_active: bool
    expires_at: datetime | None
    click_count: int
    created_at: datetime
    updated_at: datetime


class UrlCacheEntry(BaseModel):
    """Compact payload stored in Redis for hot-path redirects."""

    url_id: uuid.UUID
    original_url: str
    is_active: bool
    expires_at: datetime | None = None
