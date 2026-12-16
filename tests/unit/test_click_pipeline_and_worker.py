"""Unit tests for UA parsing, click stream producer, and batch ingestion worker."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.core.config import Settings
from app.core.user_agent import parse_user_agent
from app.services.click_stream import (
    ClickStreamService,
    build_click_event,
    extract_client_ip,
    extract_country_code,
)
from app.workers.click_worker import ClickIngestionWorker
from redis.exceptions import RedisError, ResponseError
from starlette.requests import Request


def _make_request(headers: dict[str, str], client_host: str = "198.51.100.7") -> Request:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/abc123",
        "headers": raw_headers,
        "client": (client_host, 54321),
    }
    return Request(scope)


@pytest.mark.unit
def test_parse_user_agent_classifications() -> None:
    """Verify desktop, mobile, tablet, bot, and unknown UA parsing."""
    chrome_win = parse_user_agent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    assert chrome_win.device_type == "desktop"
    assert chrome_win.browser == "Chrome"
    assert chrome_win.os == "Windows"

    safari_ios = parse_user_agent(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
        "AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
    )
    assert safari_ios.device_type == "mobile"
    assert safari_ios.browser == "Safari"
    assert safari_ios.os == "iOS"

    ipad = parse_user_agent(
        "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Firefox/120.0"
    )
    assert ipad.device_type == "tablet"
    assert ipad.browser == "Firefox"

    curl_bot = parse_user_agent("curl/8.5.0")
    assert curl_bot.device_type == "bot"
    assert curl_bot.browser == "curl"

    unknown = parse_user_agent(None)
    assert unknown.device_type == "unknown"
    assert unknown.browser == "unknown"
    assert unknown.os == "unknown"


@pytest.mark.unit
async def test_click_stream_producer_builds_and_publishes() -> None:
    """Verify IP hashing, proxy headers, XADD publishing, and Redis failure tolerance."""
    settings = Settings(ip_hash_salt="unit-test-salt", click_stream_key="clicks:test")
    req = _make_request(
        {
            "X-Forwarded-For": "203.0.113.50, 10.0.0.1",
            "Referer": "https://news.ycombinator.com/",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/132.0",
            "CF-IPCountry": "ca",
        }
    )
    assert extract_client_ip(req) == "203.0.113.50"
    assert extract_country_code(req) == "CA"

    url_id = uuid.uuid4()
    event = build_click_event(url_id=url_id, request=req, settings=settings)
    assert event.url_id == url_id
    assert len(event.ip_hash) == 64
    assert event.country == "CA"
    assert event.referrer == "https://news.ycombinator.com/"

    redis = AsyncMock()
    redis.xadd = AsyncMock(return_value="1-0")
    producer = ClickStreamService(redis=redis, settings=settings)
    await producer.publish(event)
    redis.xadd.assert_awaited_once()

    # Redis error does not propagate
    redis.xadd = AsyncMock(side_effect=RedisError("unavailable"))
    await producer.publish(event)


@pytest.mark.unit
async def test_click_worker_group_init_and_batch_processing() -> None:
    """Verify consumer group setup, batch parsing, DB write, XACK, and malformed skip."""
    settings = Settings(click_stream_key="clicks:stream", click_stream_group="workers")
    redis = AsyncMock()
    redis.xgroup_create = AsyncMock(side_effect=ResponseError("BUSYGROUP Consumer Group exists"))

    url_id = uuid.uuid4()
    now_iso = datetime.now(UTC).isoformat()
    redis.xreadgroup = AsyncMock(
        return_value=[
            (
                "clicks:stream",
                [
                    (
                        "1700000000-0",
                        {
                            "url_id": str(url_id),
                            "clicked_at": now_iso,
                            "ip_hash": "a" * 64,
                            "referrer": "https://github.com",
                            "user_agent": "Mozilla/5.0 (Windows NT 10.0) Edg/130.0",
                            "country": "US",
                        },
                    ),
                    (
                        "1700000000-1",
                        {
                            "url_id": "not-a-uuid",
                            "ip_hash": "b" * 64,
                        },
                    ),
                ],
            )
        ]
    )
    redis.xack = AsyncMock(return_value=1)

    mock_session = AsyncMock()
    mock_session.add_all = MagicMock()
    mock_session.execute = AsyncMock()
    mock_session.commit = AsyncMock()
    session_ctx = MagicMock()
    session_ctx.__aenter__ = AsyncMock(return_value=mock_session)
    session_ctx.__aexit__ = AsyncMock(return_value=None)
    session_factory = MagicMock(return_value=session_ctx)

    worker = ClickIngestionWorker(
        redis=redis,
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-test",
    )

    await worker.ensure_consumer_group()
    written = await worker.process_once(block_ms=0)

    assert written == 1
    mock_session.add_all.assert_called_once()
    mock_session.execute.assert_awaited_once()
    mock_session.commit.assert_awaited_once()
    redis.xack.assert_awaited_once_with("clicks:stream", "workers", "1700000000-0", "1700000000-1")

    worker.request_stop()
    assert worker._stop_event.is_set()
