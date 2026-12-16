# System Architecture

## High-Level Component Architecture

```mermaid
flowchart LR
    Client["Client / Browser"] -->|HTTPS / HTTP| API["FastAPI API (Async Uvicorn)"]

    subgraph Core["FastAPI Layered Application"]
        Routers["API Routers (api/v1)"] --> Services["Services (UrlService, AnalyticsService, Cache)"]
        Services --> Repos["Repositories (UrlRepository, ClickRepository, ApiKeyRepository)"]
    end

    API --> Core
    Services <-->|"Cache-Aside, Negative Cache, Stampede Lock, Sliding-Window Rate Limit"| Redis[("Redis 7")]
    Services -->|"BackgroundTasks: XADD clicks:stream"| Redis
    Repos <-->|"SQLAlchemy 2.0 Async (asyncpg)"| Postgres[("PostgreSQL 16")]

    Redis -->|"XREADGROUP (batch)"| Worker["Click Ingestion Worker"]
    Worker -->|"Bulk INSERT clicks + UPDATE click_count"| Postgres
```

---

## Redirect Hot-Path Request Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant API as FastAPI (GET /{short_code})
    participant Redis as Redis Cache & Streams
    participant DB as PostgreSQL
    participant Worker as Click Worker

    User->>API: GET /{short_code}
    API->>Redis: GET urlshortener:url:{short_code}

    alt Cache Hit (Positive)
        Redis-->>API: UrlCacheEntry JSON
        API->>API: Validate is_active & expires_at
    else Cache Hit (Negative Sentinel)
        Redis-->>API: "__NOT_FOUND__"
        API-->>User: 404 Not Found
    else Cache Miss
        Redis-->>API: nil
        API->>Redis: SET lock:url:{short_code} NX EX 5
        alt Lock Acquired
            API->>DB: SELECT * FROM urls WHERE short_code = :code AND deleted_at IS NULL
            alt Found & Active & Not Expired
                DB-->>API: Url row
                API->>Redis: SET urlshortener:url:{short_code} EX min(TTL, remaining_expiry)
            else Not Found
                DB-->>API: None
                API->>Redis: SET urlshortener:url:{short_code} "__NOT_FOUND__" EX 60
            else Inactive / Expired
                API->>Redis: DEL urlshortener:url:{short_code}
            end
            API->>Redis: Release lock (Lua compare-and-del)
        else Lock Held by Peer
            API->>API: Short jittered backoff
            API->>Redis: Re-read populated cache
        end
    end

    API-->>User: 302 Found (Location: original_url, Cache-Control: no-store)
    API-)Redis: BackgroundTasks -> XADD clicks:stream (url_id, ip_hash, referrer, ua, country)
    Worker->>Redis: XREADGROUP clicks:stream (batch)
    Worker->>DB: Bulk INSERT INTO clicks + UPDATE urls.click_count
    Worker->>Redis: XACK message IDs
```

---

## Database Entity-Relationship Diagram

```mermaid
erDiagram
    API_KEYS ||--o{ URLS : owns
    URLS ||--o{ CLICKS : records

    API_KEYS {
        uuid id PK
        varchar name
        varchar key_prefix
        varchar key_hash UK
        boolean is_active
        integer rate_limit_per_min
        timestamptz created_at
        timestamptz last_used_at
    }

    URLS {
        uuid id PK
        varchar short_code UK
        text original_url
        boolean is_custom_alias
        boolean is_active
        timestamptz expires_at
        bigint click_count
        uuid api_key_id FK
        timestamptz created_at
        timestamptz updated_at
        timestamptz deleted_at
    }

    CLICKS {
        bigint id PK
        uuid url_id FK
        timestamptz clicked_at
        varchar ip_hash
        varchar referrer
        varchar user_agent
        varchar device_type
        varchar browser
        varchar os
        varchar country
    }
```

---

## Key Architectural Mechanisms

### 1. Collision-Safe Short Code Generation
- Auto-generated links pull a monotonically increasing integer from PostgreSQL sequence `short_code_seq`.
- The sequence ID is passed through a **36-bit bijective Feistel permutation** (`app/core/security.py`), offset by `62^5`, and Base62-encoded.
- Result: guaranteed collision-free codes (`>= 6` chars) with zero predictability (`1 -> xK9a2B`, `2 -> 3mQp8L`) and no random-generation retry storms under load.

### 2. Cache Strategy & Stampede Protection
- **Cache-Aside**: `UrlService.resolve_short_url` checks Redis first (`urlshortener:url:{short_code}`).
- **Expiry-Aware TTL**: `min(CACHE_TTL_SECONDS, remaining_seconds_until_expiry)` prevents Redis from serving stale entries beyond `expires_at`, and cached entries also verify `expires_at` in-memory before redirecting.
- **Negative Caching**: Missing codes store `"__NOT_FOUND__"` for `NEGATIVE_CACHE_TTL_SECONDS` (default `60s`), shielding PostgreSQL from 404 scans/enumeration. Creating or renaming an alias warms/invalidates the key immediately.
- **Stampede Protection**: On cache miss, a singleflight Redis lock (`SET ... NX EX`) allows one worker to query PostgreSQL while concurrent requests perform brief jittered backoffs and read the freshly populated cache, releasing the lock safely via an atomic Lua compare-and-delete script.

### 3. Asynchronous Click Ingestion
- Redirects enqueue click payloads (`url_id`, salted SHA-256 `ip_hash`, `referrer`, `user_agent`, proxy geo header) to Redis Stream `clicks:stream` via FastAPI `BackgroundTasks`.
- `app/workers/click_worker.py` runs as an independent consumer-group worker (`XREADGROUP` -> User-Agent classification -> bulk PostgreSQL `INSERT` + `urls.click_count` update -> `XACK`).
