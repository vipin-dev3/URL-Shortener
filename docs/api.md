# API Reference

## Authentication

- **Public endpoints**: `GET /{short_code}`, `GET /health/live`, `GET /health/ready`
- **Authenticated endpoints**: All `/api/v1/urls*` endpoints require an `X-API-Key` header.
- **Rate limiting**: `POST /api/v1/urls` is protected by an atomic Redis sliding-window rate limiter (`X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `Retry-After` on `429`).

## Canonical Error Format

All `4xx` and `5xx` responses return a consistent JSON envelope with correlation ID:

```json
{
  "error": {
    "code": "conflict",
    "message": "Custom alias 'launch-2026' is already in use.",
    "details": {
      "short_code": "launch-2026"
    },
    "request_id": "8e3b1c12-90f3-4d2e-8fd5-3519e6635d9e"
  }
}
```

---

## Endpoints

### Health Probes

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health/live` | Liveness probe (`200 OK`) |
| `GET` | `/health/ready` | Readiness probe checking PostgreSQL (`SELECT 1`) and Redis (`PING`) (`200` or `503`) |

### URL Shortening & Redirect

#### `POST /api/v1/urls`
Create a short URL with optional `custom_alias` (`3-32` chars, `[a-zA-Z0-9_-]`) and optional expiration (`expires_at` UTC ISO-8601 or `ttl_seconds`, mutually exclusive).

```bash
curl -s -X POST http://localhost:8000/api/v1/urls \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{
    "original_url": "https://docs.python.org/3.12/",
    "custom_alias": "py312",
    "ttl_seconds": 86400
  }'
```

#### `GET /{short_code}`
Public hot-path redirect. Returns `302 Found` (or `301` when `REDIRECT_STATUS_CODE=301`) with `Location` and `Cache-Control: no-store`. Returns `404 Not Found` for unknown/deleted codes and `410 Gone` for expired or deactivated links.

```bash
curl -i http://localhost:8000/py312
```

### Link Management

#### `GET /api/v1/urls`
List links owned by the authenticated API key.
- Query params: `page` (default `1`), `page_size` (default `20`, max `100`), `is_active` (`true|false`), `search` (matches `short_code` or `original_url`).

#### `GET /api/v1/urls/{short_code}`
Fetch metadata and `click_count` for an owned link.

#### `PATCH /api/v1/urls/{short_code}`
Update `custom_alias`, `expires_at` (or `clear_expiry: true`), or `is_active`. Invalidates old and new cache entries immediately.

```bash
curl -s -X PATCH http://localhost:8000/api/v1/urls/py312 \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-local-api-key-1234567890" \
  -d '{"is_active": false}'
```

#### `DELETE /api/v1/urls/{short_code}`
Soft-delete a link (`204 No Content`) and evict its cache key.

### Analytics

All analytics endpoints support optional `start_date` and `end_date` ISO-8601 query filters:

| Method | Path | Query Params | Description |
| --- | --- | --- | --- |
| `GET` | `/api/v1/urls/{short_code}/analytics` | `granularity=day\|hour`, `start_date`, `end_date`, `limit` | Combined summary, time series, referrers, devices/browsers/OS, and geo |
| `GET` | `/api/v1/urls/{short_code}/analytics/timeseries` | `granularity=day\|hour`, `start_date`, `end_date` | Clicks over time |
| `GET` | `/api/v1/urls/{short_code}/analytics/referrers` | `limit`, `start_date`, `end_date` | Top referrer sources |
| `GET` | `/api/v1/urls/{short_code}/analytics/devices` | `limit`, `start_date`, `end_date` | Device type, browser, and OS breakdown |
| `GET` | `/api/v1/urls/{short_code}/analytics/geo` | `limit`, `start_date`, `end_date` | Country code breakdown |
