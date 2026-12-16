"""Health check endpoints for liveness and readiness probes."""

import logging

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.api.dependencies import DbSessionDep, RedisDep
from app.schemas.health import DependencyStatus, LivenessResponse, ReadinessResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/live", response_model=LivenessResponse)
async def liveness_check() -> LivenessResponse:
    """Return 200 OK when the API process is responsive."""
    return LivenessResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readiness_check(
    response: Response,
    db: DbSessionDep,
    redis: RedisDep,
) -> ReadinessResponse:
    """Verify connectivity to PostgreSQL and Redis dependencies."""
    checks: dict[str, DependencyStatus] = {}
    all_healthy = True

    try:
        await db.execute(text("SELECT 1"))
        checks["postgres"] = DependencyStatus(status="ok")
    except Exception as exc:
        all_healthy = False
        logger.warning("Readiness check failed for PostgreSQL", exc_info=exc)
        checks["postgres"] = DependencyStatus(status="error", detail="database unreachable")

    try:
        pong = await redis.ping()
        if pong:
            checks["redis"] = DependencyStatus(status="ok")
        else:
            all_healthy = False
            checks["redis"] = DependencyStatus(status="error", detail="unexpected ping response")
    except Exception as exc:
        all_healthy = False
        logger.warning("Readiness check failed for Redis", exc_info=exc)
        checks["redis"] = DependencyStatus(status="error", detail="redis unreachable")

    if not all_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="degraded", checks=checks)

    return ReadinessResponse(status="ok", checks=checks)
