# PADROM Sanctions Screening

> **Status** — Started as an internship proof of concept, now being prepared for
> production use at PADROM. Still missing before go-live: user accounts and roles,
> scheduled list sync with alerting, re-screening after list updates, and tested
> backups. Until sign-in exists, do not load real personal data without the data
> protection officer's approval.

Screens insurance counterparties against the **EU Consolidated Sanctions List** and
the **UN Security Council Consolidated List**. Built for PADROM, Romania's natural
disaster insurance pool.

## What it does

- **Single screening** of a name (optionally with date of birth, country and
  person/company type) against both lists: every potential match, with score,
  list reference and evidence checks.
- **Batch screening** of an `.xlsx` or `.csv` file: suggested column mapping
  (English/Romanian headers), background run, results page and an Excel report.
- **Review**: record false positive / true match / needs info on each hit
  (append-only). On rescreening, hits cleared before are marked "previously
  cleared" while nothing about the counterparty or the list entry has changed.
- **Audit**: every screening records the list versions, engine version and
  threshold used; hit evidence survives list re-syncs.

Results are **potential matches**: a human reviews each one before any action is
taken.

## Quick start

```bash
# 1. Copy environment files, then set POSTGRES_PASSWORD in compose/.env
cp compose/.env.example compose/.env
cp api/.env.example api/.env && cp ui/.env.example ui/.env.local

# 2. Start all services (db + api + ui) with hot reload. A one-shot "migrate"
#    service applies the database migrations before the API starts.
docker compose -f compose/docker-compose.yml -f compose/docker-compose.override.yml \
  --env-file compose/.env up

# 3. Open http://localhost:3000 and run a data sync (Sync page) before screening
```

After upgrading an existing installation, restart the stack (migrations run
on start) and then run a list sync: some columns are filled only by a sync (see the development guide).

API interactive docs: http://localhost:8000/docs

## Production

One Linux host with Docker Compose. Caddy terminates TLS and is the only
published service; the UI is served at `/` and the API at `/api`.

```bash
cp compose/.env.example compose/.env   # set POSTGRES_PASSWORD, SITE_ADDRESS, CADDY_TLS
docker compose -f compose/docker-compose.yml -f compose/docker-compose.prod.yml \
  --env-file compose/.env up -d --build
```

Migrations run on start. Health: `https://$SITE_ADDRESS/api/health` (alive) and
`/api/health/ready` (database, worker, list freshness).

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Development guide](docs/DEVELOPMENT.md)
- [Architecture Decision Records](docs/adr/)

## Project layout

```
api/      FastAPI backend + PostgreSQL
ui/       Next.js 15 frontend
compose/  Docker Compose configs
docs/     Architecture docs and ADRs
```
