"""FastAPI application factory, lifespan management, and middleware."""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from app.api.v1.health import router as health_router
from app.api.v1.redirect import router as redirect_router
from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx_var
from app.db.redis import close_redis_client, create_redis_client
from app.db.session import create_engine_from_settings, create_session_factory

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(
        level=resolved_settings.log_level,
        log_format=resolved_settings.log_format,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine_from_settings(resolved_settings)
        session_factory = create_session_factory(engine)
        redis_client = create_redis_client(resolved_settings)

        app.state.settings = resolved_settings
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.redis = redis_client

        logger.info(
            "Application started",
            extra={"app_env": resolved_settings.app_env},
        )
        try:
            yield
        finally:
            await close_redis_client(redis_client)
            await engine.dispose()
            logger.info("Application shut down cleanly")

    app = FastAPI(
        title="URL Shortener API",
        version="0.1.0",
        description="Production-grade async URL Shortener service.",
        docs_url="/docs" if not resolved_settings.is_prod else None,
        redoc_url="/redoc" if not resolved_settings.is_prod else None,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = request_id_ctx_var.set(req_id)
        start_time = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
            logger.info(
                "HTTP request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": elapsed_ms,
                },
            )
            request_id_ctx_var.reset(token)

        response.headers["X-Request-ID"] = req_id
        return response

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_v1_router)
    app.include_router(redirect_router)

    return app


app = create_app()
