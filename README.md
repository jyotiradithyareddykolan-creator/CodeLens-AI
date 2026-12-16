# CodeLens AI — Codebase Intelligence & Pull Request Analyzer

> **Tagline**: Understand Your Codebase. Catch Bugs Before They Ship.  
> **Type**: Full-Stack AI-Powered Developer Intelligence Platform.  
> **Live demo**: [codelens.indiasouthcentral.cloudapp.azure.com](https://codelens.indiasouthcentral.cloudapp.azure.com) · [Demo video](#demo)

---

## Overview

**CodeLens AI** is a developer platform that connects to GitHub repositories through a read-only GitHub App and combines Tree-sitter parsing, hybrid retrieval (PostgreSQL full-text search + pgvector embeddings) and LangGraph review workflows to provide:
1. **Codebase Intelligence**: Repository-aware RAG chat whose answers cite exact, backend-validated file/line ranges (and say so when the indexed code is not enough to answer).
2. **Automated Pull Request Analysis**: Deep multi-vector review (bugs, security, performance, breaking changes, regressions, missing tests).
3. **Cross-File Impact & Dependency Graph**: A static import/call/inheritance graph with an interactive explorer and change-impact analysis (confirmed vs. possible relationships are always distinguished).
4. **Incremental indexing**: pushes re-index only the changed files; results always come from one published commit.
5. **Read-Only Safety**: CodeLens never writes to connected repositories: no commits, merges, comments or review submissions, and it never executes repository code.

---

## Technology Stack

- **Frontend**: React 18, Vite 5, TypeScript 5, Tailwind CSS 3, React Router 6, TanStack Query 5, Axios, Lucide React, React Flow (`@xyflow/react`) with dagre layout.
- **Backend**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 (async & sync), Alembic.
- **Database & Vectors**: PostgreSQL 16 with `pgvector` extension (768-dimensional `gemini-embedding-2` embeddings) and PostgreSQL full-text search.
- **Async Queue**: Redis & Celery background workers.
- **AI & Analysis**: Google Gemini API (embeddings and generation), LangGraph (with `langchain-core`), Tree-sitter parsers.
- **Containerization**: Docker & Docker Compose.

---

## Architecture

```
 Browser ── React SPA (Vite build, served by nginx in Docker)
    │  Bearer session JWT (issued after GitHub sign-in)
    ▼
 FastAPI  /api/v1/*  (also served at /api/* for older clients)
    │  auth · repositories · indexing · search · chat · graph · pull requests · webhooks
    │                                                  ▲ HMAC-verified, idempotent
    ├── PostgreSQL 16 + pgvector ── users, installations, repositories, indexed files,
    │                               chunks, embeddings, symbols, graph, conversations,
    │                               pull requests, analyses (Alembic 001–008)
    ├── Redis ── Celery broker/results, shared rate-limit counters
    └── Celery worker ── indexing jobs, PR analyses, graph rebuilds
            │  read-only GitHub App installation tokens
            ├── GitHub REST API (trees, blobs, compare, pull requests)
            └── Google Gemini (embeddings, chat answers, AI review findings)
```

* **One published snapshot per repository.** An indexing job writes a complete snapshot
  (files, chunks, embeddings, symbols and the dependency graph) in one transaction and
  then publishes `last_indexed_commit`. Search, chat, the graph explorer and PR analysis
  all read that snapshot; a newer commit that is still indexing is reported, not mixed in.
* **Leases and fencing.** Indexing jobs and PR analyses hold a lease token; a worker that
  loses its lease (superseded, cancelled, timed out) cannot publish.
* **Reports are frozen.** A PR analysis stores its findings, impact relationships and the
  graph evidence it used; later indexing does not change a completed report, and chat
  citations keep the snippet and commit they were made from.
* **Tenant isolation.** Every repository-scoped query goes through the owner's GitHub
  installation; another user's resources answer 404, not 403.

## Main features

| Area | What it does |
|---|---|
| Sign-in & GitHub | GitHub App sign-in, installation discovery, read-only repository connection, signed webhooks |
| Indexing | Discovery with secret screening, Tree-sitter parsing, syntax-aware chunks, Gemini embeddings; initial, incremental (changed files only), full and no-op runs; rename handling; retry and recovery |
| Search & chat | Hybrid vector + keyword retrieval, grounded answers with validated file/line citations, saved conversations, citation viewer |
| Dependency explorer | Import/call/inheritance graph with confirmed vs. possible edges, callers/callees/dependents, change-impact analysis |
| PR analyzer | Commit-pinned diff analysis, deterministic rules, validated AI reviewers, graph impact with test evidence, risk score, history |
| Operations | `/health`, `/ready` (database and Redis; public, so a verdict only), per-user rate limits, structured errors |

## Demo

**Try it live:** https://codelens.indiasouthcentral.cloudapp.azure.com

A 2½-minute walkthrough on a real repository: GitHub sign-in and access, codebase chat with citations, dependency impact, and a pull request review that catches an access-control bug.



https://github.com/user-attachments/assets/764cab4d-edc4-491b-9f36-635c8272810d



## Project Structure

```
ai_code_analyzer/
|-- frontend/                 # React + Vite + TypeScript web application
|   |-- src/
|   |   |-- components/       # layout, overview, indexing, chat, graph, pull-requests
|   |   |-- pages/            # Overview, Repositories, Chat, Pull Requests, PR report,
|   |   |                     # Dependency Analysis, Review History, Settings
|   |   |-- services/api.ts   # Axios API client (session token, 401 handling)
|   |   |-- types/            # TypeScript API contracts
|   |-- nginx.conf            # SPA + /api reverse proxy for the Docker image
|   |-- Dockerfile
|
|-- backend/                  # FastAPI API and Celery worker (one image)
|   |-- app/
|   |   |-- api/v1/           # health, auth, github, webhooks, repositories, indexing,
|   |   |                     # graph, chat, pull requests
|   |   |-- core/             # settings, security (JWT, webhook HMAC), rate limiting
|   |   |-- indexing/         # discovery, parsing, chunking, embeddings, change detection,
|   |   |                     # jobs (leases), pipeline, snapshot store
|   |   |-- graph/            # extraction, resolution, queries, impact engine
|   |   |-- rag/              # query analysis, retrieval, context, generation, chat
|   |   |-- pr_analysis/      # diff analysis, rules, LangGraph workflow, runner, lifecycle
|   |   |-- models/           # SQLAlchemy models; schemas/ for Pydantic contracts
|   |   |-- workers/          # Celery app and tasks
|   |-- alembic/versions/     # migrations 001–008
|   |-- scripts/              # local end-to-end checks (disposable *_test databases only)
|   |-- tests/                # pytest suite (SQLite; PostgreSQL when configured)
|
|-- docker-compose.yml        # db, redis, backend, celery_worker, frontend
|-- docker-compose.smoke.yml  # isolated release smoke test (see Docker startup)
|-- docs/RELEASE_CHECKLIST.md # Phase 8 release-readiness checklist
|-- .env.example              # configuration template (copy to .env)
```

---

## Getting started

### Prerequisites

* Python 3.12, Node.js 20 or newer (24 was used during development), npm.
* PostgreSQL 16 with the `pgvector` extension and Redis 7. The easiest source is Docker:
  `docker compose up -d db redis`.
* A GitHub App you control (see [GitHub App setup](#github-app-setup)).
* A Google Gemini API key for embeddings, chat answers and AI review. Without one,
  indexing cannot embed, chat answers "AI chat is not configured", and PR
  analysis runs its deterministic checks only.

### Installation

```bash
git clone <this repository> && cd ai_code_analyzer
cp .env.example .env              # then edit .env (next section)

cd backend
python -m venv venv
venv\Scripts\activate             # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt

cd ../frontend
npm install
```

### Environment configuration

All configuration is read from `.env` at the repository root (see `.env.example`; every
key has a comment). The groups are:

* **Server**: `ENVIRONMENT`, `DEBUG`, `SECRET_KEY`, `FRONTEND_URL`, `BACKEND_URL`,
  `BACKEND_CORS_ORIGINS`, session lifetimes.
* **Database / Redis / Celery** URLs.
* **Gemini**: `GEMINI_API_KEY`, embedding model and dimensions, chat model.
* **GitHub App**: app id, slug, client id/secret, webhook secret, private key.
* **Limits**: per-user rate limits, indexing, RAG, PR-analysis and graph limits.

With `ENVIRONMENT=production` the API refuses to start, listing every problem without
echoing secret values, if any of the following holds:
* `SECRET_KEY` is a placeholder or too short;
* `DEBUG` or SQL echo is enabled;
* `GITHUB_WEBHOOK_SECRET`, `GITHUB_APP_ID`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` or a
  private key is missing;
* `FRONTEND_URL` or `BACKEND_URL` is not https;
* `BACKEND_CORS_ORIGINS` contains `*` or an `http://` origin.

`/docs`, `/redoc` and `/openapi.json` are disabled in production.
Never commit `.env` or the private key (`.gitignore` covers `.env`, `*.pem` and `secrets/`).

**Secure configuration checklist:** generate `SECRET_KEY` with
`python -c "import secrets; print(secrets.token_urlsafe(48))"`; keep `.env` readable only
by the deploying user; mount the private key read-only and readable by uid 10001 (the
containers' user); keep `DEBUG=False`; list only your https frontend origin in
`BACKEND_CORS_ORIGINS`.

### Database setup

```bash
docker compose up -d db           # PostgreSQL 16 + pgvector on localhost:5432
```
The container creates the database named by `POSTGRES_DB` (default `codelens_ai`). Any
PostgreSQL 16 server works if the `vector` extension is installable; migration 001 runs
`CREATE EXTENSION IF NOT EXISTS vector`.

### Redis and Celery setup

```bash
docker compose up -d redis        # Redis 7 on localhost:6379
cd backend
celery -A app.workers.celery_app worker --loglevel=info --pool=solo   # --pool=solo on Windows
```
The API only queues work; indexing, PR analyses and graph rebuilds run in the worker.
Check that a worker answers with `celery -A app.workers.celery_app inspect ping`.

### Database migrations

The schema is managed only by Alembic; the API never creates tables.
```bash
cd backend
alembic upgrade head              # apply 001–008
alembic current                   # show the applied revision
```
If you have an old local SQLite file created by an early version (tables but no
`alembic_version` table), delete it and run `alembic upgrade head`, or mark it current
with `alembic stamp head`.

### Backend startup

```bash
cd backend
uvicorn app.main:app --reload --port 8000
```
* OpenAPI docs: http://localhost:8000/api/v1/docs
* Liveness: http://localhost:8000/health · Readiness: http://localhost:8000/ready

### Frontend startup

```bash
cd frontend
npm run dev                       # http://localhost:5173
npm run build                     # type-check + production build into dist/
```
The dev server proxies `/api`, `/health` and `/ready` to http://localhost:8000. To call
another backend directly, set `VITE_API_URL` at build time and list the frontend's origin
in the backend's `BACKEND_CORS_ORIGINS`.

### Docker startup

1. `cp .env.example .env` and fill it in.
2. Make the GitHub App private key available to the containers. A host path such as
   `C:\Users\you\keys\app.pem` does not exist inside Linux containers, so Compose mounts the
   file read-only at `/run/secrets/github-app.pem` and points `GITHUB_PRIVATE_KEY_PATH` there.
   Either copy the key to `./secrets/github-app.pem` (git-ignored), or set its host path in `.env`:
   `GITHUB_PRIVATE_KEY_FILE=C:/Users/you/keys/app.pem`.
   (Compose overrides the database, Redis and Celery URLs to the container hostnames, so the
   `localhost` values in `.env` keep working for local, non-Docker development.)
3. `docker compose up --build` starts PostgreSQL + pgvector, Redis, the API (which runs
   `alembic upgrade head` first), the Celery worker and the nginx-served frontend.
4. Frontend http://localhost:5173 · API docs http://localhost:8000/api/v1/docs (not in
   production) · http://localhost:8000/health · http://localhost:8000/ready

**Containers run as non-root users.** The backend and worker run as `codelens`
(uid 10001; build argument `APP_UID`), and the frontend runs on
`nginxinc/nginx-unprivileged` (uid 101), listening on port **8080** inside the container.
The mounted private key must be readable by uid 10001: on Linux,
`chown 10001 secrets/github-app.pem && chmod 400 secrets/github-app.pem`. If it is not,
the API reports "The GitHub App private key file exists but cannot be read".
nginx sends a Content-Security-Policy, `Permissions-Policy`, `X-Frame-Options: DENY`,
`X-Content-Type-Options` and `Referrer-Policy` on every response.

**Production deployment outline:**
1. Put TLS in front of nginx (or a load balancer) and serve the SPA and `/api` from one
   https origin.
2. Set `ENVIRONMENT=production`, https `FRONTEND_URL`/`BACKEND_URL` and matching
   `BACKEND_CORS_ORIGINS`.
3. Use managed PostgreSQL 16 with pgvector and a private Redis instance. Back up
   PostgreSQL; Redis holds only queues, rate-limit counters and results.
4. Supply secrets from the environment or a secret store, never baked into images.
5. Run at least one worker. Scale the API and workers independently.

See [`docs/PRODUCTION_HARDENING.md`](docs/PRODUCTION_HARDENING.md) for the staging
validation procedure and the remaining risks.

**Isolated smoke test.** `docker-compose.smoke.yml` starts the same images as a separate
project (`codelens_smoke`) with its own containers, fresh volumes, host ports
55432/56379/58000/55173 and a database named `codelens_compose_test`. It does not load
`.env` or mount a key, so it checks startup, migrations, health and the worker, not
GitHub or Gemini:
```bash
docker compose -p codelens_smoke -f docker-compose.yml -f docker-compose.smoke.yml up -d --build
curl "http://localhost:58000/ready"   # {"ready":true,"checks":{...}}
docker compose -p codelens_smoke -f docker-compose.yml -f docker-compose.smoke.yml down -v
```
Requires Docker Compose 2.24 or newer (`!override` / `!reset` tags).

### Test commands

```bash
cd backend
pytest tests -q                   # full suite on SQLite

# Also on PostgreSQL: a DISPOSABLE database whose name ends in _test. The suite drops and
# recreates every table there and refuses any other database name.
docker exec codelens_db createdb -U postgres codelens_test
CODELENS_TEST_POSTGRES_URL=postgresql+psycopg://postgres:postgres@localhost:5432/codelens_test pytest tests -q
# PowerShell: $env:CODELENS_TEST_POSTGRES_URL="postgresql+psycopg://..."; pytest tests -q

cd ../frontend
npm test                          # Vitest
npx tsc --noEmit -p .             # type check
npm run build                     # production build
```
Useful subsets: `tests/test_platform_workflow.py` (the whole product flow across every
feature, on both databases), `tests/test_api_contracts.py` (authentication, tenant
isolation and error format for every route), `tests/test_migrations.py` (Alembic chain).

**Local end-to-end scripts** (real API, real Celery worker, Redis and PostgreSQL; GitHub
and Gemini replaced by a local fake server; each refuses a database not ending in `_test`):
* `scripts\e2e_local.py`: connect → index → search → chat.
* `scripts\e2e_pr_local.py`: webhook → PR analysis.
* `scripts\e2e_incremental_local.py`: multi-commit incremental indexing with two workers,
  supersession, renames, failure recovery and timings; see
  [Repository indexing](docs/INDEXING.md#incremental-indexing).
* `scripts\e2e_worker_crash_local.py`: a worker is killed in the middle of a job; shows how
  the job is recovered (shortened lease and stale timeouts).

Pass `--db-url` with a disposable `*_test` database and `--redis-dbs` with two **empty**
Redis databases, e.g. `--redis-dbs 10 11`.

**Real-service validation (opt-in, sends requests to Google and GitHub with `.env`
credentials):** `scripts\validate_live_services.py github-app --yes-call-real-services`
(read-only, App-level endpoints only) and `scripts\validate_live_services.py gemini
--yes-call-real-services --db-url <disposable *_test URL>` (synthetic sample files
only). Neither runs in the test suite.

---

## GitHub App setup

CodeLens uses a single **GitHub App** for both sign-in and repository access. Repository
access is read-only.

1. Create a GitHub App (GitHub → Settings → Developer settings → GitHub Apps → New).
2. **Repository permissions** (read-only): *Contents: Read*, *Metadata: Read*,
   *Pull requests: Read*. Do not grant any write permission.
3. **Subscribe to events**: *Installation*, *Installation repositories*, *Push*, *Pull request*.
   Without these, pushes and pull requests never reach CodeLens. `validate_live_services.py
   github-app` prints the App's subscribed events.
4. **Webhook URL**: `<BACKEND_URL>/api/v1/webhooks/github`, with a random **Webhook secret**.
   For local development, expose the backend with a tunnel.
5. **Callback URL**: `<BACKEND_URL>/api/v1/auth/callback`.
6. **Setup URL** (optional, recommended): `<BACKEND_URL>/api/v1/auth/github/login`, with
   *Redirect on update* enabled. Leave *Request user authorization (OAuth) during
   installation* **unchecked**: CodeLens starts its own sign-in, which carries the
   anti-CSRF `state` parameter that GitHub's install-time authorization omits.
7. Generate a private key, then fill in `.env`: `GITHUB_APP_ID`, `GITHUB_APP_SLUG`,
   `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` (the App's own client credentials),
   `GITHUB_WEBHOOK_SECRET`, and `GITHUB_PRIVATE_KEY_PATH` (or `GITHUB_PRIVATE_KEY`).

**Flow:** *Sign in with GitHub* → CodeLens lists the App installations you can access
(`GET /user/installations`) and links them to your account → *Connect Repository* lists
the repositories each installation was granted → connecting fetches the repository's
metadata from GitHub. The GitHub user token is used only during sign-in and is not
stored. Installations created while you are already a CodeLens user are also linked
from the `installation` webhook.

**Sign-in and sessions.**
* After the GitHub callback, the API creates a server-side session (table
  `auth_sessions`) and sets it as the `codelens_session` cookie: `HttpOnly`,
  `SameSite=Lax`, `Path=/`, and `Secure` when `BACKEND_URL` is https.
* The token is never put in a URL or in browser storage.
* Sessions last `ACCESS_TOKEN_EXPIRE_MINUTES` (7 days by default). There is no refresh:
  when a session expires, the user signs in again.
* *Log out* revokes the session on the server immediately. Other devices stay signed in.
* Deactivating a user ends all of their sessions at the next request.
* Cookie-authenticated writes must send `X-Requested-With`, and their `Origin` (if any)
  must be a trusted origin: `BACKEND_CORS_ORIGINS`, `FRONTEND_URL` or `BACKEND_URL`. The
  SPA does this automatically.
* Scripts and API clients may instead send `Authorization: Bearer <token>`.
* Set `SESSION_COOKIE_DOMAIN` only if the SPA and the API are on different subdomains.
* Upgrading to migration 009 signs every user out once.

**Known limitation:** an installation belongs to the first CodeLens user who links it.
Other members of the same organization do not see it yet.

---

## Feature guides

Each feature has its own guide with the API, configuration, tests and limitations:

* [Repository indexing](docs/INDEXING.md): discovery with secret screening, Tree-sitter
  parsing, syntax-aware chunks and Gemini embeddings; pushes re-index only changed files,
  with rename handling, retries and atomic publication.
* [Codebase chat](docs/CODEBASE_CHAT.md): hybrid vector and keyword retrieval, answers
  grounded in the indexed code, and backend-validated file and line citations.
* [Pull request analyzer](docs/PR_ANALYZER.md): commit-pinned diff analysis, deterministic
  rules, validated AI reviewers, risk scoring and review history.
* [Dependency graph and change impact](docs/DEPENDENCY_GRAPH.md): imports, calls and
  inheritance with confirmed vs. possible edges, and impact analysis with test evidence.
* [Release notes](docs/RELEASE_NOTES.md), [production hardening](docs/PRODUCTION_HARDENING.md),
  [release checklist](docs/RELEASE_CHECKLIST.md) and [Azure deployment](docs/DEPLOY_AZURE.md).


## Known limitations

These are the platform-wide limitations. Each feature guide lists its own details.

* **External services are not verified by the automated tests.** GitHub and Gemini are
  replaced by fakes in the tests and the end-to-end scripts.
  `scripts/validate_live_services.py` checks the real APIs on demand. Real repositories,
  PRs and webhooks have not been validated (see
  [`docs/PRODUCTION_HARDENING.md`](docs/PRODUCTION_HARDENING.md)).
* **Sessions**: there are no refresh tokens and no "sign out everywhere". Sessions last
  7 days by default.
* **Sharing**: an installation belongs to the first CodeLens user who links it; there
  are no teams or shared repositories.
* **One branch** per repository is indexed at a time.
* **Static analysis only**: the dependency graph and impact analysis are static and
  best-effort for dynamic calls; possible edges are labelled as such. Repository code is
  never executed.
* **Worker crashes**: a job whose worker dies stays `running` until
  `INDEX_STALE_JOB_MINUTES` (30 min) passes, or until the broker redelivers the task
  (about 1 hour). Data stays consistent throughout.
* **Rate limits** are per user and fixed-window; without Redis they fall back to
  per-process counters. The sign-in, webhook and indexing endpoints are not rate-limited.
* **Scale**: performance was measured on one development machine with synthetic
  repositories of up to 2,020 files. Real monorepos and concurrent users have not been
  measured.

---

## Current Status

**Phases 1–8 are implemented**:
* foundation;
* GitHub App integration: sign-in, installations, read-only repository access, webhooks;
* repository indexing: discovery, secret screening, Tree-sitter parsing, syntax-aware
  chunking, Gemini embeddings, PostgreSQL/pgvector persistence, Celery pipeline, indexing UI;
* repository-aware RAG: hybrid retrieval, token-budgeted context, grounded Gemini answers
  with validated citations, persisted conversations, chat UI with a citation viewer;
* pull request analysis: hardened webhooks, commit-pinned diff analysis, deterministic
  rules, validated LangGraph/Gemini reviewers, risk scoring, PR list, report and review
  history pages;
* dependency graph and change impact: call/inheritance extraction, cross-file resolution
  with confirmed vs. possible states, incremental builds in the index transaction, graph
  APIs, the impact engine, the Dependency Analysis page, and graph evidence in PR analyses;
* advanced incremental indexing: structured change detection with rename handling,
  partial re-indexing with configuration-aware embedding reuse, leases, fencing,
  supersession and atomic publication, branch tracking, and run summaries in the UI;
* platform integration and release readiness: cross-feature workflow and API-contract
  tests, error and timestamp hardening, frontend integration fixes, verified Docker
  images and Compose startup, and the release checklist.

Followed by a production-hardening pass: revocable cookie sessions with CSRF protection,
CSP, non-root containers, stricter production configuration, and validation against the
real GitHub App and Gemini APIs.

Release status: see [`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md) and
[`docs/PRODUCTION_HARDENING.md`](docs/PRODUCTION_HARDENING.md). CodeLens is ready for a
**controlled staging trial**, not for production.
