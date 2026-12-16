"""Public hot-path redirect endpoint with non-blocking click tracking."""

from fastapi import APIRouter, BackgroundTasks, Request, status
from fastapi.responses import RedirectResponse

from app.api.dependencies import ClickStreamDep, SettingsDep, UrlServiceDep
from app.schemas.common import ErrorResponse
from app.services.click_stream import build_click_event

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
    request: Request,
    background_tasks: BackgroundTasks,
    service: UrlServiceDep,
    click_stream: ClickStreamDep,
    settings: SettingsDep,
) -> RedirectResponse:
    """Resolve short_code, enqueue async click event, and redirect immediately."""
    entry = await service.resolve_short_url(short_code)
    event = build_click_event(url_id=entry.url_id, request=request, settings=settings)
    background_tasks.add_task(click_stream.publish, event)

    return RedirectResponse(
        url=entry.original_url,
        status_code=settings.redirect_status_code,
        headers={"Cache-Control": "no-store"},
    )
