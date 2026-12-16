"""Unit tests for health endpoints, request ID middleware, and error envelope."""

from unittest.mock import AsyncMock

import pytest
from app.api.dependencies import get_db_session, get_redis
from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.main import create_app
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


@pytest.fixture
def test_app() -> FastAPI:
    """Create a FastAPI app configured for unit testing."""
    settings = Settings(app_env="test", log_format="console")
    return create_app(settings=settings)


@pytest.mark.unit
async def test_liveness_returns_ok_and_request_id(test_app: FastAPI) -> None:
    """GET /health/live returns 200 OK and echoes or generates X-Request-ID."""
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/health/live", headers={"X-Request-ID": "trace-42"})

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers["X-Request-ID"] == "trace-42"


@pytest.mark.unit
async def test_readiness_returns_ok_when_db_and_redis_healthy(test_app: FastAPI) -> None:
    """GET /health/ready returns 200 when both Postgres and Redis succeed."""
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(return_value=1)
    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)

    test_app.dependency_overrides[get_db_session] = lambda: mock_db
    test_app.dependency_overrides[get_redis] = lambda: mock_redis

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/health/ready")

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "checks": {
            "postgres": {"status": "ok", "detail": None},
            "redis": {"status": "ok", "detail": None},
        },
    }


@pytest.mark.unit
async def test_readiness_returns_503_when_dependency_fails(test_app: FastAPI) -> None:
    """GET /health/ready returns 503 degraded if Postgres or Redis fails."""
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(side_effect=RuntimeError("connection refused"))
    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)

    test_app.dependency_overrides[get_db_session] = lambda: mock_db
    test_app.dependency_overrides[get_redis] = lambda: mock_redis

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/health/ready")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["postgres"]["status"] == "error"
    assert body["checks"]["redis"]["status"] == "ok"


@pytest.mark.unit
async def test_app_error_handler_formats_uniform_error_envelope(test_app: FastAPI) -> None:
    """Global exception handler wraps AppError into canonical JSON envelope."""

    @test_app.get("/_test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Short code not found", details={"short_code": "missing"})

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/_test/not-found", headers={"X-Request-ID": "err-req-1"})

    assert resp.status_code == 404
    assert resp.json() == {
        "error": {
            "code": "not_found",
            "message": "Short code not found",
            "details": {"short_code": "missing"},
            "request_id": "err-req-1",
        }
    }
