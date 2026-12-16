"""Application configuration via Pydantic v2 settings and environment variables."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "url-shortener"
    app_env: Literal["dev", "test", "prod"] = "dev"
    debug: bool = False
    base_url: str = "http://localhost:8000"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"

    # Security & Auth
    secret_key: str = Field(
        default="change-me-in-production-use-at-least-32-chars",
        min_length=16,
    )
    ip_hash_salt: str = Field(
        default="change-me-ip-salt-in-production",
        min_length=8,
    )
    bootstrap_api_key: str | None = "dev-local-api-key-1234567890"
    bootstrap_api_key_name: str = "local-dev"

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/url_shortener"
    db_pool_size: int = Field(default=20, ge=1, le=200)
    db_max_overflow: int = Field(default=10, ge=0, le=200)
    db_pool_timeout: int = Field(default=30, ge=1, le=120)
    db_echo: bool = False

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_key_prefix: str = "urlshortener"

    # Caching & Redirects
    cache_ttl_seconds: int = Field(default=3600, ge=1)
    negative_cache_ttl_seconds: int = Field(default=60, ge=1)
    cache_lock_ttl_seconds: int = Field(default=5, ge=1)
    redirect_status_code: Literal[301, 302] = 302

    # Rate Limiting
    rate_limit_enabled: bool = True
    rate_limit_create_requests: int = Field(default=60, ge=1)
    rate_limit_create_window_seconds: int = Field(default=60, ge=1)

    # URL & Alias Validation
    max_url_length: int = Field(default=2048, ge=64, le=8192)
    min_alias_length: int = Field(default=3, ge=2, le=16)
    max_alias_length: int = Field(default=32, ge=8, le=64)
    blocked_domains: str = ""
    reserved_aliases: str = (
        "api,health,docs,redoc,openapi.json,admin,metrics,static,favicon.ico,robots.txt"
    )

    # Click Tracking Stream & Worker
    click_stream_key: str = "clicks:stream"
    click_stream_group: str = "click-workers"
    click_stream_maxlen: int = Field(default=100_000, ge=100)
    click_worker_batch_size: int = Field(default=100, ge=1, le=5000)
    click_worker_block_ms: int = Field(default=2000, ge=100, le=30000)

    @field_validator("redirect_status_code", mode="before")
    @classmethod
    def coerce_redirect_status_code(cls, value: int | str) -> int:
        """Coerce string environment values like '302' into integers for Literal validation."""
        return int(value)

    @field_validator("base_url")
    @classmethod
    def normalize_base_url(cls, value: str) -> str:
        """Strip trailing slash from base URL."""
        return value.rstrip("/")

    @property
    def is_prod(self) -> bool:
        """Return True when running in production environment."""
        return self.app_env == "prod"

    @property
    def is_test(self) -> bool:
        """Return True when running in test environment."""
        return self.app_env == "test"

    @property
    def base_host(self) -> str:
        """Extract lowercase host (with optional port) from base_url."""
        parsed = urlparse(self.base_url)
        return (parsed.netloc or "").lower()

    @property
    def blocked_domains_set(self) -> frozenset[str]:
        """Parse comma-separated blocked domains into a normalized frozenset."""
        return frozenset(
            item.strip().lower() for item in self.blocked_domains.split(",") if item.strip()
        )

    @property
    def reserved_aliases_set(self) -> frozenset[str]:
        """Parse comma-separated reserved aliases into a lowercase frozenset."""
        return frozenset(
            item.strip().lower() for item in self.reserved_aliases.split(",") if item.strip()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
