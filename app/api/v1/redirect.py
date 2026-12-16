"""Public hot-path redirect endpoint."""

from fastapi import APIRouter, status
from fastapi.responses import RedirectResponse

from app.api.dependencies import SettingsDep, UrlServiceDep
from app.schemas.common import ErrorResponse

router = APIRouter(tags=["Redirect"])


@router.get(
    "/{short_code}",
    status_code=status.HTTP_302_FOUND,
    responses={
        status.HTTP_301_MOVED_PERMANENTLY: {"description": "Permanent redirect to original URL"},
        status.HTTP_302_FOUND: {"description": "Temporary redirect to original URL"},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_410_GONE: {"model": ErrorResponse},
    },
)
async def redirect_to_original(
    short_code: str,
    service: UrlServiceDep,
    settings: SettingsDep,
) -> RedirectResponse:
    """Resolve short_code via Redis cache-aside / PostgreSQL and redirect to original URL."""
    entry = await service.resolve_short_url(short_code)
    return RedirectResponse(
        url=entry.original_url,
        status_code=settings.redirect_status_code,
        headers={"Cache-Control": "no-store"},
    )
