# URL Shortener Backend

[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)](.github/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64)](https://docs.astral.sh/ruff/)
[![Mypy Strict](https://img.shields.io/badge/types-mypy%20strict-blue)](https://mypy-lang.org/)

A production-grade, asynchronous URL Shortener backend built with **FastAPI**, **PostgreSQL (SQLAlchemy 2.0 + Alembic)**, and **Redis** (cache-aside, sliding-window rate limiting, and Redis Streams click ingestion).

---

## Features

- **Collision-Safe Short Codes**: Base62 encoding over a PostgreSQL sequence (`short_code_seq`) permuted with a 36-bit bijective Feistel cipher (non-sequential, `>= 6` chars, zero retry loops).
- **Custom Aliases & URL Validation**: Scheme (`http`/`https`), max length, domain blocklist, self-referencing protection, allowed charset (`[a-zA-Z0-9_-]`), reserved keywords, and `409 Conflict` handling.
- **Fast Cache-Aside Hot Path (`GET /{short_code}`)**:
  - Redis lookup (`urlshortener:url:{short_code}`) -> (on miss) PostgreSQL -> populate cache -> redirect.
  - Expiry-aware TTLs (`min(CACHE_TTL, remaining_expiry)`), `410 Gone` for expired/inactive links, negative caching for `404`s, and distributed singleflight locks (`SET NX EX` + Lua release) against cache stampedes.
- **Non-Blocking Click Tracking & Analytics**:
  - Redirects enqueue click events to Redis Streams (`XADD`) in FastAPI `BackgroundTasks`.
  - Dedicated worker (`app/workers/click_worker.py`) consumes batches via `XREADGROUP`, enriches User-Agent (device/browser/OS) & salted IP hashes, and bulk-inserts into PostgreSQL.
  - Analytics endpoints for total clicks, unique visitors, hourly/daily time-series, top referrers, device/browser/OS breakdown, and country breakdown with date-range filters.
- **Management & Security**:
  - `X-API-Key` authentication (SHA-256 hashed in `api_keys`), Redis Lua sliding-window rate limiting, paginated listing, partial updates (`PATCH`) with cache invalidation, and soft deletion (`DELETE`).
  - Structured JSON logging with `X-Request-ID` correlation, uniform error envelopes, and `/health/live` + `/health/ready` probes.

---

## Quickstart (One Command)

```bash
cp .env.example .env
make up
```

This starts PostgreSQL, Redis, runs Alembic migrations (`alembic upgrade head`), launches the FastAPI server on `http://localhost:8000`, and starts the Redis Streams click worker.

Interactive OpenAPI docs (in `dev` mode): `http://localhost:8000/docs`

### Local Development (Without Docker for API)

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
make install
make migrate
make run
# In a second terminal:
make worker
```

---

## API Examples (`curl`)

### 1. Create a Short URL (Auto-Generated Code)

```bash
curl -s -X POST http://localhost:8000/api/v1/urls \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{"original_url": "https://fastapi.tiangolo.com/async/"}'
```

### 2. Create with Custom Alias & TTL

```bash
curl -s -X POST http://localhost:8000/api/v1/urls \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{
    "original_url": "https://docs.python.org/3.12/",
    "custom_alias": "py312",
    "ttl_seconds": 3600
  }'
```

### 3. Follow Redirect (Public Hot Path)

```bash
curl -i http://localhost:8000/py312
```

### 4. View Analytics

```bash
curl -s "http://localhost:8000/api/v1/urls/py312/analytics?granularity=hour" \
  -H "X-API-Key: dev-local-api-key-1234567890"
```

### 5. Update & Soft-Delete

```bash
curl -s -X PATCH http://localhost:8000/api/v1/urls/py312 \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{"custom_alias": "python-312", "is_active": true}'

curl -i -X DELETE http://localhost:8000/api/v1/urls/python-312 \
  -H "X-API-Key: dev-local-api-key-1234567890"
```

---

## Testing & Quality Checks

```bash
make lint        # ruff check + ruff format --check
make typecheck   # mypy --strict app
make test-unit   # fast isolated unit tests
make test-int    # end-to-end tests against real Postgres & Redis (testcontainers or env)
make coverage    # full test suite with 85%+ coverage gate
```

Load testing guide and Locust script: [tests/load/locustfile.py](tests/load/locustfile.py) and [tests/load/README.md](tests/load/README.md).

---

## Design Decisions & Trade-Offs

1. **`302 Found` vs `301 Moved Permanently` (Default: `302`)**
   - Browsers aggressively cache `301` redirects locally, which bypasses the server—breaking click analytics, link deactivation, and `410 Gone` expiration enforcement.
   - Defaulting to `302` with `Cache-Control: no-store` guarantees accurate tracking and instant updates/expiry, while keeping `REDIRECT_STATUS_CODE` configurable (`301`/`302`) for SEO-focused deployments.
2. **Sequence + Feistel Permutation + Base62 vs Random Strings / UUIDs**
   - Purely random short codes require existence checks and retry loops as keyspace fills; raw auto-incrementing Base62 leaks business volume (`1`, `2`, `3`).
   - Passing a PostgreSQL sequence (`short_code_seq`) through a bijective 36-bit Feistel permutation yields unpredictable, compact (`>= 6` char), collision-free codes in `O(1)` time.
3. **Cache-Aside + Negative Caching + Stampede Lock**
   - Negative caching (`60s` sentinel) protects PostgreSQL from bot/crawler 404 floods; singleflight Redis locks prevent thundering herds when a viral link expires from cache; expiry-aware TTLs keep Redis consistent with `expires_at`.
4. **Redis Streams + Batch Worker vs Inline Click Writes**
   - Writing click analytics synchronously inside `GET /{short_code}` would turn every redirect into a PostgreSQL write transaction. Publishing to Redis Streams in `BackgroundTasks` and draining batches via `XREADGROUP` keeps redirects fast while providing durable backpressure.

---

## Documentation

- [Architecture, Request Flow & ER Diagrams](docs/architecture.md)
- [API Reference](docs/api.md)
- [Deployment & Scaling Guide](docs/deployment.md)

---

## What I'd Improve Next

- **Time-Partitioned `clicks` Table**: Declarative monthly partitioning on `clicks.clicked_at` plus scheduled archival/rollups into daily summary tables for multi-year retention at scale.
- **Dead-Letter Queue & Pending-Entry Reclaiming (`XAUTOCLAIM`)**: Automatically reclaim un-ACKed messages from crashed workers after a visibility timeout and route poison payloads to a DLQ stream.
- **MaxMind GeoIP2 / Edge Geo Enrichment**: Built-in offline `.mmdb` IP-to-country lookup in the click worker when requests arrive directly without reverse-proxy `CF-IPCountry` headers.
- **OpenTelemetry Tracing & Prometheus Metrics**: Export `/metrics` (cache hit ratio, redirect p99 latency, stream lag) and distributed traces across API -> Redis -> Worker -> Postgres.
