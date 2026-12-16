"""Shortened URL ORM model and sequence definition."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Sequence,
    String,
    Text,
    desc,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.api_key import ApiKey

short_code_seq = Sequence(
    "short_code_seq",
    start=1,
    increment=1,
    metadata=Base.metadata,
)


class Url(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Shortened URL mapping with expiry, soft-delete, and ownership metadata."""

    __tablename__ = "urls"
    __table_args__ = (
        Index("ix_urls_short_code", "short_code", unique=True),
        Index("ix_urls_api_key_created", "api_key_id", desc("created_at")),
    )

    short_code: Mapped[str] = mapped_column(String(32), nullable=False)
    original_url: Mapped[str] = mapped_column(Text, nullable=False)
    is_custom_alias: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    click_count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    api_key: Mapped["ApiKey | None"] = relationship("ApiKey", lazy="selectin")
