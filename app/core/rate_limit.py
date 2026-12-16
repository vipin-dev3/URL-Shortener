"""Redis-backed atomic sliding-window rate limiter."""

import math
import time
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

# Atomic sliding-window rate limiter using Redis sorted sets.
# KEYS[1] = rate limit zset key
# ARGV[1] = current timestamp in ms
# ARGV[2] = window start timestamp in ms
# ARGV[3] = max requests allowed in window
# ARGV[4] = window size in seconds (for PEXPIRE)
# ARGV[5] = unique member id
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_start_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local window_sec = tonumber(ARGV[4])
local member = ARGV[5]

redis.call("ZREMRANGEBYSCORE", key, "-inf", window_start_ms)
local count = redis.call("ZCARD", key)

if count >= limit then
    local oldest = redis.call("ZRANGE", key, 0, 0, "WITHSCORES")
    local retry_ms = window_sec * 1000
    if oldest[2] ~= nil then
        retry_ms = math.max(1, (tonumber(oldest[2]) + (window_sec * 1000)) - now_ms)
    end
    return {0, count, retry_ms}
end

redis.call("ZADD", key, now_ms, member)
redis.call("PEXPIRE", key, window_sec * 1000)
return {1, count + 1, 0}
"""


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Outcome of a sliding-window rate limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int


class SlidingWindowRateLimiter:
    """Atomic Redis sliding-window rate limiter."""

    def __init__(self, redis: Redis, key_prefix: str = "urlshortener") -> None:
        self._redis = redis
        self._key_prefix = key_prefix
        self._script = self._redis.register_script(_SLIDING_WINDOW_LUA)

    async def check(
        self,
        *,
        identifier: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitResult:
        """Check and record one request for `identifier` inside the sliding window."""
        now_ms = int(time.time() * 1000)
        window_start_ms = now_ms - (window_seconds * 1000)
        key = f"{self._key_prefix}:ratelimit:{identifier}"
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}"

        raw_result: list[int] = await self._script(
            keys=[key],
            args=[now_ms, window_start_ms, limit, window_seconds, member],
        )
        allowed = bool(int(raw_result[0]))
        current_count = int(raw_result[1])
        retry_ms = int(raw_result[2])

        remaining = max(0, limit - current_count)
        retry_after_seconds = math.ceil(retry_ms / 1000) if not allowed else 0
        return RateLimitResult(
            allowed=allowed,
            limit=limit,
            remaining=remaining,
            retry_after_seconds=retry_after_seconds,
        )
