"""Health check response schemas."""

from typing import Literal

from pydantic import BaseModel


class DependencyStatus(BaseModel):
    """Individual dependency probe status."""

    status: Literal["ok", "error"]
    detail: str | None = None


class LivenessResponse(BaseModel):
    """Response for GET /health/live."""

    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    """Response for GET /health/ready."""

    status: Literal["ok", "degraded"]
    checks: dict[str, DependencyStatus]
