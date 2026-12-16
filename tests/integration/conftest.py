"""Pytest fixtures for real PostgreSQL and Redis integration tests."""

import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass

import pytest
from app.core.config import Settings
from app.db.base import Base
from app.db.redis import close_redis_client, create_redis_client
from app.db.session import create_engine_from_settings, create_session_factory
from app.main import create_app
from app.models import ApiKey, Click, Url  # noqa: F401
from app.workers.click_worker import ClickIngestionWorker
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@dataclass(frozen=True, slots=True)
class BackingUrls:
    """Connection URLs for integration backing services."""

    database_url: str
    redis_url: str


@pytest.fixture(scope="session")
def backing_urls() -> Iterator[BackingUrls]:
    """Resolve TEST_DATABASE_URL/TEST_REDIS_URL or start Postgres+Redis testcontainers."""
    env_db = os.getenv("TEST_DATABASE_URL")
    env_redis = os.getenv("TEST_REDIS_URL")
    if env_db and env_redis:
        yield BackingUrls(database_url=env_db, redis_url=env_redis)
        return

    from testcontainers.postgres import PostgresContainer
    from testcontainers.redis import RedisContainer

    with (
        PostgresContainer("postgres:16-alpine") as pg_container,
        RedisContainer("redis:7-alpine") as redis_container,
    ):
        sync_pg_url = pg_container.get_connection_url()
        async_pg_url = sync_pg_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
        if async_pg_url.startswith("postgresql://"):
            async_pg_url = async_pg_url.replace("postgresql://", "postgresql+asyncpg://", 1)

        redis_host = redis_container.get_container_host_ip()
        redis_port = redis_container.get_exposed_port(6379)
        redis_url = f"redis://{redis_host}:{redis_port}/0"
        yield BackingUrls(database_url=async_pg_url, redis_url=redis_url)


@pytest.fixture
def integration_settings(backing_urls: BackingUrls) -> Settings:
    """Create Settings pointing at the integration Postgres and Redis instances."""
    return Settings(
        app_env="test",
        log_format="console",
        base_url="http://testserver",
        database_url=backing_urls.database_url,
        redis_url=backing_urls.redis_url,
        bootstrap_api_key="integration-api-key-123456",
        bootstrap_api_key_name="integration",
        rate_limit_enabled=True,
        rate_limit_create_requests=20,
        rate_limit_create_window_seconds=60,
        cache_ttl_seconds=3600,
        negative_cache_ttl_seconds=30,
        blocked_domains="blocked.example",
    )


@pytest.fixture
async def integration_app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    """Create FastAPI app with fresh Postgres tables and flushed Redis per test."""
    app = create_app(settings=integration_settings)
    engine: AsyncEngine = create_engine_from_settings(integration_settings)
    session_factory = create_session_factory(engine)
    redis_client: Redis = create_redis_client(integration_settings)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER SEQUENCE short_code_seq RESTART WITH 1"))

    await redis_client.flushdb()

    app.state.settings = integration_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.redis = redis_client

    try:
        yield app
    finally:
        await close_redis_client(redis_client)
        await engine.dispose()


@pytest.fixture
async def client(integration_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """HTTPX AsyncClient bound to the integration FastAPI app."""
    async with AsyncClient(
        transport=ASGITransport(app=integration_app),
        base_url="http://testserver",
    ) as async_client:
        yield async_client


@pytest.fixture
async def click_worker(
    integration_app: FastAPI,
    integration_settings: Settings,
) -> ClickIngestionWorker:
    """Configured ClickIngestionWorker bound to integration Postgres and Redis."""
    worker = ClickIngestionWorker(
        redis=integration_app.state.redis,
        session_factory=integration_app.state.session_factory,
        settings=integration_settings,
        consumer_name="integration-worker",
    )
    await worker.ensure_consumer_group()
    return worker
