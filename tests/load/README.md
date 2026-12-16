# Load Testing Notes (`GET /{short_code}`)

## Running the Load Test

Start the full stack (`make up`), then run Locust in headless mode against `http://localhost:8000`:

```bash
locust -f tests/load/locustfile.py \
  --host http://localhost:8000 \
  --users 100 \
  --spawn-rate 20 \
  --run-time 60s \
  --headless
```

To focus exclusively on redirect throughput without hitting the creation rate limit (`60 req/min` default), either raise `RATE_LIMIT_CREATE_REQUESTS` in `.env` during the benchmark or pre-seed links in `on_start`.

## Redirect Hot-Path Performance Profile

The `GET /{short_code}` endpoint is engineered so the steady-state cache-hit path performs **zero PostgreSQL queries**:

1. **Redis `GET` (`urlshortener:url:{short_code}`)** — single round-trip JSON lookup.
2. **In-memory expiry & active flag validation** — avoids DB reads for active or expired links.
3. **Immediate `302 Found` response** — `Cache-Control: no-store`.
4. **Post-response `BackgroundTasks` -> Redis `XADD`** — click events are appended to `clicks:stream` outside the critical response path and drained in batches (`XREADGROUP`) by `app/workers/click_worker.py`.

### Expected Bottlenecks & Tuning

- **Single Uvicorn worker vs multi-worker**: Run `uvicorn app.main:app --workers 4` (or Gunicorn with `uvicorn.workers.UvicornWorker`) in production to saturate multi-core CPUs.
- **Redis connection pool**: Configured at `max_connections=50` in `app/db/redis.py`; raise alongside Uvicorn worker concurrency when scaling beyond ~5,000 RPS per node.
- **Note**: Benchmark numbers depend on host CPU, Docker networking overhead, and worker count; run the command above against your target deployment environment to capture baseline p50/p95/p99 latencies before capacity planning.
