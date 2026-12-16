"""Shortened URL creation endpoint (authenticated & rate-limited)."""

from fastapi import APIRouter, Depends, status

from app.api.dependencies import ApiKeyDep, UrlServiceDep, enforce_create_rate_limit
from app.schemas.common import ErrorResponse
from app.schemas.url import UrlCreateRequest, UrlResponse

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
