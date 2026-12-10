# URL Shortener

A production-grade URL shortener built with **FastAPI**, **SQLAlchemy 2.0 (async)** and optional **Redis**.

It turns `https://example.com/a/very/long/path?with=params` into `http://<host>:8000/aZ3kP9x`,
redirects in about a millisecond from cache, and is designed to stay correct when many users
create links at the same time.

> This project runs on a **local network (LAN)** and is not publicly hosted.
> The [Deployment security](#deployment-security-tls--ddos) section explains what to add
> before putting it on the internet.

---

## Features

| Area | What's included |
|---|---|
| **Short codes** | Cryptographically random 7-char Base62 codes; uniqueness enforced by a database `UNIQUE` constraint with automatic retry |
| **Database** | PostgreSQL when `DATABASE_URL` is set, otherwise **automatic fallback to SQLite** |
| **Caching** | Redis when `REDIS_URL` is set, otherwise an in-process LRU cache. Redis outages fall back to the database |
| **Performance** | Cache-first redirects, negative caching of unknown codes, buffered click counting (no DB write per redirect) |
| **Security** | API-key auth, per-caller rate limiting, strict URL validation, security headers, no stack traces leaked |
| **Operations** | JSON structured logs with request ids, `/health` + `/ready` probes, graceful shutdown with final click flush |
| **Quality** | Alembic migrations, typed code (mypy strict), ruff, pytest suite, GitHub Actions CI against SQLite *and* PostgreSQL + Redis |
| **Expiry & control** | Optional link expiry (`410 Gone`), disable links (`DELETE`), click stats |

---

## Architecture

```mermaid
flowchart LR
    U[Client / Browser] -->|POST /api/v1/links| API
    U -->|GET /code| API
    subgraph API[FastAPI app]
        R[Routers] --> S[LinkService]
    end
    S -->|1. lookup| C[(Cache<br/>Redis or in-memory)]
    S -->|2. on miss| DB[(Database<br/>PostgreSQL or SQLite)]
    S -.->|record click| B[Click buffer]
    B -.->|flush every N s| DB
```

**Redirect path (hot path):**

1. Reject malformed codes immediately (no cache or DB hit).
2. Look up the code in the cache, which answers most requests.
3. On a miss, read from the database, then cache the result (or cache "not found" for 5 min).
4. Return `302` and record the click **in memory**. A background task adds the counts to the database.

**Create path:** validate URL → generate random code → `INSERT` → on a duplicate code, retry with a
new one → warm the cache → return the short link.

### Project structure

```
src/shortener/
  main.py           # app factory + lifespan (startup/shutdown)
  config.py         # settings from env vars, DB fallback logic
  db.py             # engine (Postgres pool or SQLite with WAL)
  codes.py          # random Base62 code generation
  cache.py          # Redis / in-memory cache, fail-open
  ratelimit.py      # fixed-window rate limiter
  clicks.py         # buffered click counter
  middleware.py     # request id, access log, security headers
  exceptions.py     # domain errors -> RFC 9457 problem+json
  health.py         # /health and /ready
  links/            # models, schemas, repository, service, router
migrations/         # Alembic migrations
tests/              # pytest suite
```

---

## How short codes are generated (and why they don't collide)

### The algorithm

```
1. code = 7 random characters from [0-9A-Za-z]      (Python `secrets`, OS CSPRNG)
2. INSERT INTO links (code, long_url, ...) VALUES (...)
3. links.code has a UNIQUE constraint:
     success            -> done
     duplicate rejected -> transaction rolls back, generate a new code, retry (max 5)
4. All attempts failed -> HTTP 503 + error log (practically unreachable, see the math)
```

The logic lives in [`links/service.py`](src/shortener/links/service.py) (`_insert_with_unique_code`)
and [`codes.py`](src/shortener/codes.py).

### Why collisions are practically impossible

7 Base62 characters give **62⁷ ≈ 3.52 trillion** possible codes.
The chance that a new code clashes with an existing one is `stored links / 3.52 trillion`:

| Links stored | Chance one new code collides | Chance all 5 attempts collide |
|---|---|---|
| 1 million | 1 in 3.5 million | ~1 in 10³² |
| 100 million | 1 in 35,000 | ~1 in 10²² |
| 1 billion | 1 in 3,500 | ~1 in 10¹⁷ |

A collision costs one extra `INSERT`. It never produces a wrong redirect, because the database
refuses to store a duplicate. If the table ever reaches billions of rows, set `CODE_LENGTH=8`
(218 trillion codes). Existing 7-character links keep working because lookups accept any
supported length.

### Why it's safe with many users at the same time

The **database's `UNIQUE` constraint is the only source of truth**, and it is enforced atomically:

```
User A: INSERT code='aZ3kP9x'  ──► accepted
User B: INSERT code='aZ3kP9x'  ──► rejected (unique violation) ──► retries with 'Q81bXr2' ──► accepted
```

Even if two requests generate the same code at the same moment, on different workers or machines,
the database lets exactly one of them commit. The other gets an `IntegrityError` and retries.

We deliberately **do not** check whether a code exists before inserting it (`SELECT` then `INSERT`).
That approach has a race window: another request can insert the same code between the two
statements. It also costs an extra query on every create. Relying on the constraint is both
safer and faster.

### Alternatives considered

| Approach | Why not |
|---|---|
| Auto-increment id → Base62 | Codes are sequential and guessable (`abc1`, `abc2`, ...), so all links can be enumerated |
| Hash of the URL (MD5/SHA, truncated) | Truncation still collides, the same URL always gets the same code, and it still needs a constraint |
| UUID | Far too long for a *short* URL |
| Random code + `SELECT` pre-check | Race condition between check and insert, plus an extra query |
| **Random code + `UNIQUE` constraint + retry (chosen)** | Unpredictable, simple, race-free, and needs only one query in the normal case |

---

## Database selection and fallback

```
DATABASE_URL set?  ── yes ──► PostgreSQL (asyncpg, pooled connections, pre-ping)
        │
        no / empty
        ▼
SQLite at SQLITE_PATH (default: data/shortener.db), directory created automatically
```

- `postgres://` and `postgresql://` URLs are rewritten to the async driver automatically, so the
  connection string from most providers works as is.
- SQLite runs in **WAL mode** with a busy timeout, so readers never block writers and concurrent
  writers queue instead of failing.
- The same Alembic migrations work on both databases.
- `/ready` reports which backend is active.

**When to use which:** SQLite is ideal for a single machine on a LAN. Use PostgreSQL when you run
several app instances or need managed backups.

## Cache selection and fallback

- `REDIS_URL` set → Redis, shared by all workers.
- Not set → in-process LRU cache (bounded by `MEMORY_CACHE_MAX_ENTRIES`). Run a **single worker**
  in this mode, because each process has its own cache.
- **Redis down at runtime → the app keeps working.** Cache reads become misses (served by the
  database), and rate limiting fails open instead of blocking traffic. `/ready` shows
  `"cache": "degraded"`.

---

## Quick start

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Debosmitaroy99/url-shortener.git
cd url-shortener
uv sync                              # install dependencies
cp .env.example .env                 # optional: adjust settings
uv run alembic upgrade head          # create tables (SQLite by default)
uv run uvicorn shortener.main:create_app --factory --port 8000
```

Open the interactive API docs at http://localhost:8000/docs.

### Make it reachable on your LAN

```bash
# .env
BASE_URL=http://192.168.1.20:8000     # this machine's LAN IP, used to build short links
API_KEYS=change-me-long-random-key

uv run uvicorn shortener.main:create_app --factory --host 0.0.0.0 --port 8000
```

Allow port 8000 through the OS firewall. Other devices on the network can then use the short links.

### With Docker (PostgreSQL + Redis)

```bash
docker compose up --build
```

---

## API

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/api/v1/links` | API key | Create a short link (`201`) |
| `GET` | `/api/v1/links/{code}` | API key | Link details + click count |
| `DELETE` | `/api/v1/links/{code}` | API key | Disable a link (`204`) |
| `GET` | `/{code}` | none | Redirect (`302`), `404` unknown, `410` expired |
| `GET` | `/health` | none | Liveness |
| `GET` | `/ready` | none | Readiness: database + cache status |

```bash
curl -X POST http://localhost:8000/api/v1/links \
  -H "Content-Type: application/json" -H "X-API-Key: $API_KEY" \
  -d '{"url": "https://example.com/very/long/path", "expires_in_days": 30}'
```

```json
{
  "code": "aZ3kP9x",
  "short_url": "http://localhost:8000/aZ3kP9x",
  "long_url": "https://example.com/very/long/path",
  "created_at": "2026-12-10T10:00:00Z",
  "expires_at": "2027-01-09T10:00:00Z"
}
```

Errors use [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) `application/problem+json`:

```json
{"type": "about:blank", "title": "Link not found", "status": 404, "detail": "Link not found", "instance": "/zzzzzzz"}
```

### Why 302 and not 301?

A `301` is cached permanently by browsers, so later visits never reach the server. Clicks would go
uncounted, and disabling a link would have no effect for people who had already visited it. A
`302` with `Cache-Control: no-store` keeps both working. The cache keeps the cost of this
roughly one memory lookup per visit.

---

## Configuration

All settings are environment variables (or `.env`). See [`.env.example`](.env.example).

| Variable | Default | Description |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` refuses to start without `API_KEYS` |
| `BASE_URL` | `http://localhost:8000` | Public origin used in returned short links |
| `DATABASE_URL` | *(empty → SQLite)* | PostgreSQL URL, e.g. `postgresql://user:pass@host:5432/db` |
| `SQLITE_PATH` | `data/shortener.db` | SQLite file used when `DATABASE_URL` is empty |
| `REDIS_URL` | *(empty → memory)* | e.g. `redis://localhost:6379/0` |
| `API_KEYS` | *(empty → open)* | Comma-separated keys for create/manage endpoints |
| `CODE_LENGTH` | `7` | Length of new codes (4–16) |
| `CODE_MAX_ATTEMPTS` | `5` | Retries when a generated code already exists |
| `RATE_LIMIT_PER_MINUTE` | `30` | Create requests per caller per minute |
| `CACHE_TTL_SECONDS` | `86400` | How long resolved links stay cached |
| `NEGATIVE_CACHE_TTL_SECONDS` | `300` | How long "not found" is cached |
| `MEMORY_CACHE_MAX_ENTRIES` | `10000` | Size bound for the in-memory cache |
| `CLICK_FLUSH_INTERVAL_SECONDS` | `10` | How often click counts are written to the DB |
| `CORS_ORIGINS` | *(empty)* | Comma-separated allowed origins for browser clients |
| `LOG_LEVEL` | `INFO` | Log level |

---

## Security

Implemented in the app:

- **API keys** for creating and managing links, compared in constant time. Rate limits are keyed
  by a hash of the key, never the raw key.
- **Rate limiting** per API key, or per IP in open mode, returning `429` with `Retry-After`.
- **URL validation:** only `http` and `https`, at most 2,048 characters, a host is required, and
  links that point back to the shortener (redirect loops) are rejected. `javascript:`, `data:`
  and similar schemes are refused.
- **Unpredictable codes** from a CSPRNG, so links can't be enumerated.
- **Security headers:** `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and HSTS
  automatically when `BASE_URL` is `https`.
- **No internal details leaked:** unexpected errors return a generic `500` and the details go
  to the logs only.
- **Safe production defaults:** `ENVIRONMENT=production` refuses to start without API keys. The
  container runs as a non-root user.

### Deployment security (TLS & DDoS)

> **Not configured in this repository on purpose.** The app runs on a trusted LAN and is not
> publicly hosted. Before exposing it to the internet, add the following at the infrastructure
> level.

**TLS / HTTPS**

- Terminate TLS in a reverse proxy (Nginx, Caddy, Traefik) or a managed load balancer, using
  certificates from Let's Encrypt or your cloud provider.
- Redirect all HTTP traffic to HTTPS. Set `BASE_URL=https://your-domain`, which also turns on the
  HSTS header (`Strict-Transport-Security`).
- Run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy-ip>` so client IPs (used for
  rate limiting and logs) come from `X-Forwarded-For`, and only trust your own proxy.
- Allow TLS 1.2+ only, and keep the app port closed to everything except the proxy.

**DDoS and abuse protection**

- Put a CDN or WAF (for example Cloudflare, AWS CloudFront + WAF, or Azure Front Door) in front
  of the service. It absorbs volumetric attacks and blocks malicious traffic before it reaches
  the app.
- Add edge rate limiting at the CDN or proxy in addition to the app's own limiter, so floods are
  stopped before they use app resources.
- Set connection and request timeouts and body-size limits at the proxy.
- Scan target URLs against a threat feed (for example the Google Safe Browsing API) and add a
  "report link" flow, so the shortener can't be used to disguise phishing or malware.
- Store secrets (`API_KEYS`, database credentials) in a secrets manager, not in `.env` files.
- Use a managed database with automated backups and point-in-time recovery.

---

## Testing and quality

```bash
uv run pytest            # test suite (SQLite + in-memory cache)
uv run ruff check .      # lint
uv run ruff format .     # format
uv run mypy              # strict type checking
```

The tests cover the create/redirect flow, **forced code collisions and the retry**, 50
**concurrent creates producing unique codes**, invalid URLs, expiry (`410`), disabling links, click
counting, auth, rate limiting, the health probes, the SQLite fallback, and a check that the
Alembic migration matches the ORM models.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint, type checks and the full suite
twice: once on SQLite with the memory cache, and once against real **PostgreSQL + Redis** services.

---

## Design trade-offs

- **Each create makes a new link.** The same long URL shortened twice gets two codes, so each
  link has its own stats, expiry and disable switch.
- **Click counts are eventually consistent.** They may lag by up to
  `CLICK_FLUSH_INTERVAL_SECONDS`, and a hard crash (not a normal shutdown) can lose that window
  of counts. This is the price of never writing to the database during a redirect.
- **Fixed-window rate limiting** is simple and cheap. A caller can send up to 2× the limit across
  a window boundary, which is acceptable here.
- **Run migrations as a separate step** (`alembic upgrade head`) before starting new app versions.
  Don't run them on app startup, where several instances could run them at once.

## Possible extensions

- Custom aliases (`/my-campaign`). These fit the same `UNIQUE` constraint, returning `409` when an
  alias is taken.
- User accounts and per-user link lists.
- Detailed analytics (referrer, country, time series) via an event stream.
- QR code generation for each link.
- Prometheus `/metrics` endpoint and OpenTelemetry tracing.
