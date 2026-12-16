"""Shared Pydantic v2 schemas for errors and pagination."""

from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Canonical structured error body."""

    code: str
    message: str
    details: Any = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    """Top-level error response envelope."""

    error: ErrorDetail


class PaginationMeta(BaseModel):
    """Pagination metadata for list endpoints."""

    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total_items: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class PaginatedResponse[T](BaseModel):
    """Generic paginated list response."""

    items: list[T]
    pagination: PaginationMeta
