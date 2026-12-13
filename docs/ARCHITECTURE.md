# Architecture

## System overview

```
Browser ──► Caddy (443, TLS) ──► Next.js UI   /       (port 3000, internal)
                    │
                    └──────────► FastAPI API  /api/*  (port 8000, internal)
                                     │
                                     │ asyncpg
                                     ▼
                               PostgreSQL 16  (port 5432, internal)
```

In development there is no proxy: the UI on port 3000 forwards `/api/*` to the
API itself (a Next.js rewrite).

The UI is a presentation layer only. All business logic lives in the API service.

## Services

### `api` — FastAPI backend
- **Async throughout** — `async def` endpoints, `async with` DB sessions via SQLAlchemy 2.0
- **Pydantic v2** for request/response validation and settings management
- **RapidFuzz** for fuzzy name matching against the loaded sanctions lists
- **Alembic** (async template) for schema migrations
- Port: **8000**

### `ui` — Next.js 15 frontend
- **App Router** — React Server Components where no interactivity is needed
- **TanStack Query v5** for server-state caching and background refetch
- **React Hook Form + Zod** for validated form inputs
- **shadcn/ui** (New York style, Slate base) for accessible UI primitives
- Port: **3000**

### `db` — PostgreSQL 16
- Single database: `padrom`
- Schema managed entirely by Alembic migrations in `api/alembic/`
- Persistent volume in Docker Compose; ephemeral in CI

## Package layout (`api/src/`)

| Package      | Responsibility                                    |
|--------------|---------------------------------------------------|
| `screening/` | POST /v1/screen/entity, GET /v1/screen/history — in-memory name index + matching (ADR 0004), normaliser v2 (ADR 0007), evidence checks and country table (ADR 0008) |
| `batch/`     | /v1/batch — spreadsheet upload, column mapping, background worker, Excel export (ADR 0005) |
| `ingestion/` | Fetch + parse EU/UN lists into the DB; records a `list_sync` version per sync (ADR 0006); reference numbers and entry details (ADR 0008) |
| `review/`    | /v1/review — append-only hit decisions, previously-cleared carry-over (ADR 0006) |
| `audit/`     | Placeholder only — no endpoint yet; screening history is served by `screening/` |

## Design decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| ORM      | SQLAlchemy 2.0 async | Native async, mature ecosystem |
| Matching | RapidFuzz, in-memory index | Both lists fit in memory; no search cluster needed (ADR 0004) |
| State    | PostgreSQL only | One stateful service to run and back up |
| Batch jobs | Postgres-backed queue (`FOR UPDATE SKIP LOCKED`), worker runs in the API process | No new infrastructure (ADR 0005) |
| Audit evidence | Hit snapshots, list versions per screening, append-only decisions (DB trigger) | Results stay explainable after re-syncs (ADR 0006) |
| Review evidence | DOB / country / type checks shown to reviewers, never automatic | Reviewer decides (ADR 0008) |
| Deploy   | Docker Compose on one host, Caddy for TLS and a single origin | Enough for the load; no cluster to operate |
| Frontend | Next.js 15 App Router | Modern, pairs well with shadcn/ui |

See `docs/adr/` for formal Architecture Decision Records.
