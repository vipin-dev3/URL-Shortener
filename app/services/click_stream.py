"""Redis Streams click event producer for non-blocking redirect tracking."""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.security import hash_ip

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ClickStreamEvent:
    """Lightweight click payload captured at redirect time."""

    url_id: uuid.UUID
    clicked_at: datetime
    ip_hash: str
    referrer: str | None
    user_agent: str | None
    country: str | None


def extract_client_ip(request: Request) -> str:
    """Extract client IP address, honoring leftmost X-Forwarded-For when present."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        first_hop = forwarded.split(",")[0].strip()
        if first_hop:
            return first_hop
    if request.client and request.client.host:
        return request.client.host
    return "0.0.0.0"  # noqa: S104


def extract_country_code(request: Request) -> str | None:
    """Extract 2-letter ISO country code from reverse-proxy geo headers if provided."""
    for header in ("CF-IPCountry", "X-Country-Code", "CloudFront-Viewer-Country"):
        raw = request.headers.get(header)
        if raw:
            code = raw.strip().upper()
            if len(code) == 2 and code.isalpha() and code != "XX":
                return code
    return None


def build_click_event(
    *,
    url_id: uuid.UUID,
    request: Request,
    settings: Settings,
) -> ClickStreamEvent:
    """Build a privacy-preserving click event from an incoming redirect request."""
    raw_ip = extract_client_ip(request)
    raw_referrer = request.headers.get("Referer")
    raw_ua = request.headers.get("User-Agent")

    return ClickStreamEvent(
        url_id=url_id,
        clicked_at=datetime.now(UTC),
        ip_hash=hash_ip(raw_ip, settings.ip_hash_salt),
        referrer=raw_referrer[:512] if raw_referrer else None,
        user_agent=raw_ua[:512] if raw_ua else None,
        country=extract_country_code(request),
    )


class ClickStreamService:
    """Publishes click events to a Redis Stream for asynchronous batch persistence."""

    def __init__(self, redis: Redis, settings: Settings) -> None:
        self._redis = redis
        self._settings = settings

    async def publish(self, event: ClickStreamEvent) -> None:
        """Append a click event to the Redis Stream; logs and swallows Redis errors."""
        fields: dict[str, str | int | float | bytes] = {
            "url_id": str(event.url_id),
            "clicked_at": event.clicked_at.isoformat(),
            "ip_hash": event.ip_hash,
            "referrer": event.referrer or "",
            "user_agent": event.user_agent or "",
            "country": event.country or "",
        }
        try:
            await self._redis.xadd(
                self._settings.click_stream_key,
                fields,  # type: ignore[arg-type]
                maxlen=self._settings.click_stream_maxlen,
                approximate=True,
            )
        except RedisError as exc:
            logger.warning(
                "Failed to enqueue click event to Redis stream",
                extra={"url_id": str(event.url_id)},
                exc_info=exc,
            )
