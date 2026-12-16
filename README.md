# URL Shortener

[![CI](https://github.com/vipin-dev3/URL-Shortener/actions/workflows/ci.yml/badge.svg)](https://github.com/vipin-dev3/URL-Shortener/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-0.1.0-blue)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Python 3.12 | 3.13](https://img.shields.io/badge/python-3.12%20%7C%203.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64)](https://docs.astral.sh/ruff/)
[![Mypy Strict](https://img.shields.io/badge/types-mypy%20strict-blue)](https://mypy-lang.org/)

A production-grade, asynchronous URL Shortener API service built with **FastAPI**, **PostgreSQL**, and **Redis**—engineered so redirect lookups stay sub-millisecond in cache while preserving accurate analytics, link expiration, and abuse protection.

---

## 1. What Does It Do?

### The Problem It Solves
Simple URL shorteners either hit the database on every redirect (slowing down the hot path and risking stampedes on viral links) or use `301` browser caching that breaks analytics, link deactivation, and expiration enforcement.

**URL Shortener** separates the **public redirect hot path** (`GET /{short_code}`) from **durable click ingestion** (`Redis Streams` -> batch PostgreSQL worker), giving you fast cache-aside redirects, collision-safe Base62 short codes, custom aliases, TTLs (`410 Gone`), rate limiting, and rich click analytics.

### Sample API Walkthrough (Real Captured Output)

Reproducible via [`python docs/demo_requests.py`](docs/demo_requests.py) (or renderable as a terminal GIF with [`vhs docs/demo.tape`](docs/demo.tape)):

```text
=== 1. Readiness Check (GET /health/ready) ===
HTTP 200
{
  "status": "ok",
  "checks": {
    "postgres": { "status": "ok", "detail": null },
    "redis": { "status": "ok", "detail": null }
  }
}

=== 2. Create Short URL (POST /api/v1/urls) ===
HTTP 201
{
  "id": "11111111-2222-3333-4444-555555555555",
  "short_code": "py312",
  "short_url": "http://localhost:8000/py312",
  "original_url": "https://docs.python.org/3.12/",
  "is_custom_alias": true,
  "is_active": true,
  "expires_at": "2026-12-16T08:36:57.691659Z",
  "click_count": 0,
  "created_at": "2026-12-16T07:36:57.691659Z",
  "updated_at": "2026-12-16T07:36:57.691659Z"
}

=== 3. Public Redirect Hot Path (GET /py312) ===
HTTP 302
Location: https://docs.python.org/3.12/
Cache-Control: no-store

=== 4. Analytics Overview (GET /api/v1/urls/py312/analytics?granularity=hour) ===
HTTP 200
{
  "summary": {
    "short_code": "py312",
    "total_clicks": 1,
    "unique_visitors": 1,
    "first_click_at": "2026-12-16T07:36:57.733764Z",
    "last_click_at": "2026-12-16T07:36:57.733764Z"
  },
  "granularity": "hour",
  "time_series": [{ "bucket": "2026-12-16T07:00:00Z", "clicks": 1 }],
  "top_referrers": [{ "label": "Direct", "clicks": 1 }],
  "devices": [{ "label": "bot", "clicks": 1 }],
  "browsers": [{ "label": "curl", "clicks": 1 }],
  "operating_systems": [{ "label": "unknown", "clicks": 1 }],
  "countries": [{ "label": "US", "clicks": 1 }]
}

=== 5. Soft Delete (DELETE /api/v1/urls/py312) ===
HTTP 204
```

### Key Features
- **Collision-Safe Short Codes**: Base62 encoding over PostgreSQL sequence `short_code_seq` permuted with a 36-bit bijective Feistel cipher (`>= 6` chars, unpredictable, zero retry loops).
- **Custom Aliases & URL Validation**: Enforces `http`/`https` schemes, max length, blocked domains/subdomains, self-referencing link rejection, alias charset (`[a-zA-Z0-9_-]`), reserved keywords, and `409 Conflict` checks.
- **Expiration & Lifecycle**: Optional `expires_at` or `ttl_seconds` (`410 Gone` after expiry), `PATCH` updates, soft deletion (`DELETE`), and paginated listing.
- **Cache-Aside + Stampede & Negative Protection**: Expiry-aware Redis TTLs, short-lived `__NOT_FOUND__` negative caching, and distributed singleflight locks (`SET NX EX` + Lua release).
- **Async Click Pipeline & Analytics**: Non-blocking Redis Streams `XADD` on redirect -> batch worker (`XREADGROUP`) -> PostgreSQL `clicks` & `urls.click_count`, powering summary, hourly/daily time-series, referrer, device/browser/OS, and country breakdowns.
- **Security & Observability**: `X-API-Key` SHA-256 auth, atomic Redis Lua sliding-window rate limiting, structured JSON logs with `X-Request-ID`, uniform JSON error envelopes, and `/health/live` + `/health/ready`.

---

## 2. How Does It Work?

```mermaid
flowchart LR
    Client["Client / Browser"] -->|HTTP/HTTPS| API["FastAPI API (Async Uvicorn)"]

    subgraph App["Layered Backend"]
        Routers["Routers (api/v1)"] --> Services["Services (URL, Cache, Analytics)"]
        Services --> Repos["Repositories (SQLAlchemy 2.0 Async)"]
    end

    API --> App
    Services <-->|"Cache-Aside, Negative Cache, Stampede Lock, Rate Limit"| Redis[("Redis 7")]
    Services -->|"BackgroundTasks: XADD clicks:stream"| Redis
    Repos <-->|"asyncpg"| Postgres[("PostgreSQL 16")]

    Redis -->|"XREADGROUP (batch)"| Worker["Click Ingestion Worker"]
    Worker -->|"Bulk INSERT + click_count update"| Postgres
```

1. **Create (`POST /api/v1/urls`)**: Authenticates `X-API-Key`, checks the Redis sliding-window rate limit, validates the URL/alias, allocates a code from `short_code_seq` (or claims `custom_alias`), stores in PostgreSQL, and warms Redis.
2. **Redirect (`GET /{short_code}`)**: Looks up `urlshortener:url:{short_code}` in Redis. On hit, checks active/expiry state and immediately returns `302 Found` (`Cache-Control: no-store`). On miss, acquires a singleflight Redis lock (`SET NX EX`), queries PostgreSQL once, populates Redis (or negative-caches `"__NOT_FOUND__"`), and schedules a non-blocking `XADD` to `clicks:stream`.
3. **Click Ingestion**: `app/workers/click_worker.py` reads batches from `clicks:stream`, parses device/browser/OS and salted IP hashes, bulk-inserts rows into `clicks`, increments `urls.click_count`, and `XACK`s messages.

See [docs/architecture.md](docs/architecture.md) for the full sequence diagram, ER diagram, and design trade-offs (`302` vs `301`, Feistel permutation, cache invalidation).

---

## 3. How Do I Run It?

### Option A: Quick Start with Docker (< 60 Seconds)

```bash
git clone https://github.com/vipin-dev3/URL-Shortener.git
cd URL-Shortener
cp .env.example .env
make up
```

This builds the non-root container image, starts PostgreSQL & Redis, runs `alembic upgrade head`, launches the API at `http://localhost:8000` (`/docs` enabled in `dev`), and starts the click worker.

<details>
<summary>Standalone Docker image build & run (without Compose)</summary>

```bash
docker build -t url-shortener:local .
docker run --rm -p 8000:8000 --env-file .env url-shortener:local
```

</details>

### Option B: Install & Run from Source

Requires **Python 3.12+**, **PostgreSQL 16+**, and **Redis 7+** (this project is an API service rather than a standalone CLI/PyPI library):

```bash
git clone https://github.com/vipin-dev3/URL-Shortener.git
cd URL-Shortener
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"    # or: pip install -r requirements.lock
cp .env.example .env       # point DATABASE_URL & REDIS_URL to your instances
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
# In a second terminal:
python -m app.workers.click_worker
```

### Sample `curl` Requests

```bash
# Create with custom alias & 1-hour TTL
curl -s -X POST http://localhost:8000/api/v1/urls \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{"original_url": "https://docs.python.org/3.12/", "custom_alias": "py312", "ttl_seconds": 3600}'

# Follow redirect
curl -i http://localhost:8000/py312

# View hourly analytics
curl -s "http://localhost:8000/api/v1/urls/py312/analytics?granularity=hour" \
  -H "X-API-Key: dev-local-api-key-1234567890"

# Update alias or active flag, then soft-delete
curl -s -X PATCH http://localhost:8000/api/v1/urls/py312 \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{"custom_alias": "python-312", "is_active": true}'

curl -i -X DELETE http://localhost:8000/api/v1/urls/python-312 \
  -H "X-API-Key: dev-local-api-key-1234567890"
```

### API Endpoint Reference

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health/live` | Public | Liveness probe |
| `GET` | `/health/ready` | Public | PostgreSQL & Redis readiness probe |
| `GET` | `/{short_code}` | Public | Hot-path redirect (`301`/`302`, `404`, `410`) + async click capture |
| `POST` | `/api/v1/urls` | `X-API-Key` | Create short URL (rate-limited) |
| `GET` | `/api/v1/urls` | `X-API-Key` | Paginated list (`page`, `page_size`, `is_active`, `search`) |
| `GET` | `/api/v1/urls/{short_code}` | `X-API-Key` | Link details and `click_count` |
| `PATCH` | `/api/v1/urls/{short_code}` | `X-API-Key` | Update alias, expiry, or `is_active` |
| `DELETE` | `/api/v1/urls/{short_code}` | `X-API-Key` | Soft-delete link and evict cache |
| `GET` | `/api/v1/urls/{short_code}/analytics` | `X-API-Key` | Combined analytics overview (`start_date`, `end_date`, `granularity`) |
| `GET` | `/api/v1/urls/{short_code}/analytics/{timeseries\|referrers\|devices\|geo}` | `X-API-Key` | Granular analytics breakdowns |

Full request/response schemas and error codes: [docs/api.md](docs/api.md).

### Key Configuration Reference (`.env.example`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `dev` | `dev`, `test`, or `prod` (hides `/docs` & `/redoc` in `prod`) |
| `BASE_URL` | `http://localhost:8000` | Public origin for `short_url` & self-link protection |
| `SECRET_KEY` / `IP_HASH_SALT` | *(change in prod)* | Secret material & salted SHA-256 IP hashing |
| `BOOTSTRAP_API_KEY` | `dev-local-api-key-1234567890` | Initial auto-provisioned dev key (unset in prod once seeded) |
| `DATABASE_URL` | `postgresql+asyncpg://...` | Async SQLAlchemy PostgreSQL DSN |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection URL (cache, rate limits, streams) |
| `CACHE_TTL_SECONDS` / `NEGATIVE_CACHE_TTL_SECONDS` | `3600` / `60` | Positive and negative cache TTLs |
| `REDIRECT_STATUS_CODE` | `302` | `302` (accurate tracking/expiry) or `301` |
| `RATE_LIMIT_CREATE_REQUESTS` / `_WINDOW_SECONDS` | `60` / `60` | Sliding-window create limit per key/IP |
| `BLOCKED_DOMAINS` / `RESERVED_ALIASES` | `evil.example,...` / `api,health,...` | Domain blocklist & protected route keywords |

See [.env.example](.env.example) for all 29 environment variables and [docs/deployment.md](docs/deployment.md) for VPS & cloud deployment instructions.

### Annotated Folder Structure

```text
Url-Shortener/
├── app/
│   ├── api/v1/          # HTTP routers (urls, redirect, analytics, health) + DI wiring
│   ├── core/            # Settings, JSON logging, exceptions, security/Base62, validators, rate limiter
│   ├── db/              # Async SQLAlchemy engine/session, Redis pool, Alembic migrations
│   ├── models/          # ORM models (api_keys, urls, clicks) + short_code_seq
│   ├── repositories/    # Data-access layer (URL CRUD, sequence fetch, click aggregations)
│   ├── schemas/         # Pydantic v2 request/response/cache contracts
│   ├── services/        # Business logic (cache-aside, URL service, click stream, analytics)
│   └── workers/         # Standalone Redis Streams consumer (`click_worker.py`)
├── docs/                # Architecture diagrams, API docs, deployment guide, demo script & VHS tape
├── tests/
│   ├── unit/            # Isolated unit & FastAPI ASGITransport tests
│   ├── integration/     # End-to-end tests against real PostgreSQL + Redis
│   └── load/            # Locust load test script & performance notes
├── .github/workflows/   # CI (lint, mypy, OS/Python matrix, Postgres+Redis coverage, pip-audit) & Release
├── Dockerfile           # Multi-stage, non-root production container image
├── docker-compose.yml   # One-command stack (postgres, redis, migrate, api, worker)
├── Makefile             # Common dev, test, lint, migration, and Compose commands
├── pyproject.toml       # Project metadata, dependencies, Ruff, Mypy strict, Pytest & coverage config
└── requirements.lock    # Frozen dependency versions for reproducible environments
```

---

## 4. What Did You Build It With?

| Dependency | Role & Justification |
| --- | --- |
| **FastAPI** (`>=0.115.0`) | High-throughput async HTTP framework with native OpenAPI & dependency injection |
| **Uvicorn** (`>=0.32.0`) | Fast ASGI server (`uvloop`/`httptools` support) for async request handling |
| **SQLAlchemy 2.0** (`>=2.0.36`) + **asyncpg** (`>=0.30.0`) | Typed async ORM/Core queries over PostgreSQL's fastest Python driver |
| **Alembic** (`>=1.14.0`) | Version-controlled async database schema migrations |
| **Redis** (`redis>=5.2.0`) | Cache-aside store, atomic Lua rate limiting, and durable Redis Streams buffering |
| **Pydantic v2 & pydantic-settings** (`>=2.10.0`) | Runtime request/response validation and typed `.env` configuration |
| **pytest / pytest-asyncio / httpx / testcontainers** | Async unit & real-container integration testing (`85%+` coverage gate in CI) |
| **Ruff & Mypy (strict)** | Fast linting/formatting (`ruff`) and full static type safety (`mypy --strict`) |
| **Locust** (`>=2.32.0`) | Load testing the `GET /{short_code}` redirect hot path |

### Testing & Verification

```bash
make lint        # ruff check + format check across app, tests, docs
make typecheck   # mypy --strict app
make test-unit   # fast isolated unit tests (no external services required)
make test-int    # integration tests against real Postgres + Redis (Docker or env URLs)
make coverage    # full test suite with 85%+ coverage gate
```

---

## Roadmap

- Time-partitioned `clicks` table (`clicked_at` monthly range partitions) and daily rollup tables
- `XAUTOCLAIM` pending-entry recovery + Dead-Letter Queue for crashed click workers
- Offline MaxMind GeoIP2 `.mmdb` enrichment when proxy geo headers are absent
- OpenTelemetry distributed tracing & Prometheus `/metrics` endpoint

---

## Contributing, Security & License

- **Contributing**: See [CONTRIBUTING.md](CONTRIBUTING.md) for dev setup, code checks, and PR guidelines.
- **Security**: Report vulnerabilities privately per [SECURITY.md](SECURITY.md).
- **Changelog**: Tracked in [CHANGELOG.md](CHANGELOG.md).
- **License**: Released under the [MIT License](LICENSE).
