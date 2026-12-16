"""Shortened URL creation and lifecycle management endpoints."""

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.dependencies import ApiKeyDep, UrlServiceDep, enforce_create_rate_limit
from app.schemas.common import ErrorResponse, PaginatedResponse
from app.schemas.url import UrlCreateRequest, UrlResponse, UrlUpdateRequest

router = APIRouter(prefix="/urls", tags=["URLs"])


@router.post(
    "",
    response_model=UrlResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_create_rate_limit)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_429_TOO_MANY_REQUESTS: {"model": ErrorResponse},
    },
)
async def create_short_url(
    payload: UrlCreateRequest,
    api_key: ApiKeyDep,
    service: UrlServiceDep,
) -> UrlResponse:
    """Create a new shortened URL with an optional custom alias and expiration."""
    return await service.create_short_url(payload, api_key_id=api_key.id)


@router.get(
    "",
    response_model=PaginatedResponse[UrlResponse],
    responses={status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse}},
)
async def list_urls(
    api_key: ApiKeyDep,
    service: UrlServiceDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None, min_length=1, max_length=128),
) -> PaginatedResponse[UrlResponse]:
    """List paginated short URLs owned by the authenticated API key."""
    return await service.list_urls(
        api_key_id=api_key.id,
        is_active=is_active,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{short_code}",
    response_model=UrlResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def get_url_details(
    short_code: str,
    api_key: ApiKeyDep,
    service: UrlServiceDep,
) -> UrlResponse:
    """Retrieve metadata for a shortened URL."""
    return await service.get_url_details(short_code, api_key_id=api_key.id)


@router.patch(
    "/{short_code}",
    response_model=UrlResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
    },
)
async def update_url(
    short_code: str,
    payload: UrlUpdateRequest,
    api_key: ApiKeyDep,
    service: UrlServiceDep,
) -> UrlResponse:
    """Update alias, expiration, or active status of a short URL."""
    return await service.update_url(short_code, payload, api_key_id=api_key.id)


@router.delete(
    "/{short_code}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def delete_url(
    short_code: str,
    api_key: ApiKeyDep,
    service: UrlServiceDep,
) -> Response:
    """Soft-delete a short URL and invalidate its cache entry."""
    await service.delete_url(short_code, api_key_id=api_key.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
