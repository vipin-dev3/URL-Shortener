# Deployment Guide

## Environment Variables

Configure via `.env` (or container secrets in production). Reference `.env.example`:

| Variable | Default | Description |
| --- | --- | --- |
| `APP_ENV` | `dev` | `dev`, `test`, or `prod` (disables `/docs` and `/redoc` in `prod`) |
| `BASE_URL` | `http://localhost:8000` | Public origin used in `short_url` and self-reference checks |
| `SECRET_KEY` | *(change in prod)* | Application secret (>= 16 chars) |
| `IP_HASH_SALT` | *(change in prod)* | Secret salt for SHA-256 IP hashing (>= 8 chars) |
| `BOOTSTRAP_API_KEY` | `dev-local-api-key-1234567890` | Initial API key auto-provisioned on first use (set empty in prod once keys are seeded) |
| `DATABASE_URL` | `postgresql+asyncpg://...` | Async PostgreSQL connection string |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection string |
| `CACHE_TTL_SECONDS` | `3600` | Default positive cache TTL |
| `NEGATIVE_CACHE_TTL_SECONDS` | `60` | Negative cache TTL for 404 short codes |
| `REDIRECT_STATUS_CODE` | `302` | `302` (accurate analytics & expiry) or `301` |
| `RATE_LIMIT_ENABLED` | `true` | Enable/disable Redis sliding-window rate limiter |
| `RATE_LIMIT_CREATE_REQUESTS` | `60` | Max creations per window |
| `RATE_LIMIT_CREATE_WINDOW_SECONDS` | `60` | Sliding-window duration in seconds |
| `BLOCKED_DOMAINS` | `""` | Comma-separated blocked domains |

---

## Option 1: Docker Compose on a VPS (Ubuntu + Caddy TLS)

1. **Provision server** (Ubuntu 24.04 LTS, Docker Engine + Compose plugin installed).
2. **Clone and configure environment**:
   ```bash
   git clone <your-repo-url> /opt/url-shortener
   cd /opt/url-shortener
   cp .env.example .env
   # Edit .env: set APP_ENV=prod, BASE_URL=https://sho.rt, strong SECRET_KEY, IP_HASH_SALT,
   # POSTGRES_PASSWORD, and remove or rotate BOOTSTRAP_API_KEY.
   ```
3. **Start the stack** (`postgres`, `redis`, `migrate`, `api`, `worker`):
   ```bash
   docker compose up -d --build
   ```
   The `migrate` service automatically runs `alembic upgrade head` before `api` and `worker` start.
4. **Terminate TLS with Caddy** (`/etc/caddy/Caddyfile`):
   ```caddyfile
   sho.rt {
       reverse_proxy 127.0.0.1:8000 {
           header_up X-Forwarded-For {remote_host}
       }
   }
   ```
5. **Backups**: Schedule `pg_dump` via cron/systemd timer and enable Redis AOF persistence (already configured via `--appendonly yes` in `docker-compose.yml`).

---

## Option 2: Cloud Container Deployment (Fly.io / Railway / AWS ECS)

### Fly.io / Railway
1. Provision managed **PostgreSQL** and managed **Redis** (e.g., Upstash / Railway Redis / Fly Postgres).
2. Deploy **two processes** from the same `Dockerfile`:
   - **Web service**: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2` (health check on `/health/ready`).
   - **Worker service**: `python -m app.workers.click_worker`.
3. Configure release command / pre-deploy job:
   ```bash
   alembic upgrade head
   ```

### AWS ECS (Fargate)
- Push the multi-stage image to ECR.
- Create an RDS PostgreSQL 16 instance and ElastiCache Redis 7 cluster in private subnets.
- Store `SECRET_KEY`, `IP_HASH_SALT`, `DATABASE_URL`, and `REDIS_URL` in AWS Secrets Manager.
- Run a one-off ECS Task (`alembic upgrade head`) during deployment pipelines before updating the API Service (behind an ALB targeting `/health/ready`) and Worker Service.

---

## Database Migrations

- Apply all migrations:
  ```bash
  alembic upgrade head
  ```
- Generate a new migration after editing ORM models:
  ```bash
  alembic revision --autogenerate -m "describe change"
  ```

---

## Scaling Notes

1. **API Horizontal Scaling**: The API is stateless. Scale `api` replicas behind a load balancer; run `--workers` matched to vCPU count (`2 * cores` or `1 worker per vCPU` for async I/O).
2. **PostgreSQL Connection Pooling**: Set `DB_POOL_SIZE` + `DB_MAX_OVERFLOW` carefully relative to `max_connections` across all API + worker replicas, or place **PgBouncer** (transaction pooling) in front of PostgreSQL.
3. **Click Worker Scaling**: Multiple `worker` replicas sharing the same `CLICK_STREAM_GROUP` (`click-workers`) automatically partition Redis Stream messages across consumers (`XREADGROUP`) without duplicate inserts.
4. **Clicks Table Growth**: At high click volume (tens of millions of rows), partition `clicks` monthly by `clicked_at` using PostgreSQL declarative range partitioning and archive old partitions to cold storage.
