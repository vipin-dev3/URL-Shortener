# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-16

### Added
- FastAPI async URL shortener backend with layered architecture (`api` -> `services` -> `repositories` -> `models`/`schemas`).
- Collision-safe Base62 short code generation using PostgreSQL sequence `short_code_seq` and a 36-bit bijective Feistel permutation.
- Custom alias support with length, character-set, reserved-word validation, and `409 Conflict` handling.
- URL validation (HTTP/HTTPS scheme, max length, blocked domains, self-referencing link protection).
- Public `GET /{short_code}` hot-path redirect (`302` default, configurable `301`) backed by Redis cache-aside, expiry-aware TTLs, negative caching, and singleflight stampede locks.
- Expiration support (`expires_at` / `ttl_seconds`) returning `410 Gone` after expiry.
- `X-API-Key` authentication (SHA-256 hashed in `api_keys`) and atomic Redis Lua sliding-window rate limiting on creation.
- Link management endpoints (`GET /api/v1/urls`, `GET /api/v1/urls/{short_code}`, `PATCH /api/v1/urls/{short_code}`, `DELETE /api/v1/urls/{short_code}`) with cache invalidation.
- Non-blocking click tracking via Redis Streams (`XADD`) and batch ingestion worker (`app/workers/click_worker.py`) into PostgreSQL.
- Analytics endpoints (`/analytics`, `/timeseries`, `/referrers`, `/devices`, `/geo`) with date-range filters and hourly/daily granularity.
- Structured JSON logging with `X-Request-ID`, uniform JSON error envelopes, `/health/live`, and `/health/ready`.
- Multi-stage non-root `Dockerfile`, `docker-compose.yml`, Alembic initial migration, Locust load-test script, unit & integration tests, and architecture/API/deployment docs.
