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
  [Advanced Incremental Indexing](#advanced-incremental-indexing-phase-7).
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

## Repository indexing (Phase 3)

```
POST /repositories/{id}/index ──► indexing_jobs (queued) ──► Redis ──► Celery worker
                                                                         │
  resolve branch → commit SHA (pinned)                                   │
  list tree at commit (truncated trees walked per directory)             │
  path filters: language, vendor/build dirs, credential files, size      │
  fetch only new/changed blobs → binary/generated/minified checks        │
  secret scan (file excluded on any finding; values never logged)        │
  Tree-sitter parse (symbols, imports, exports)                          │
  syntax-aware chunks (exact bytes + 1-based lines)                      │
  Gemini embeddings for unseen texts (saved per batch)                   │
  one transaction: files, symbols, chunks, dependencies, job result ◄────┘
```

* **Incremental:** files are compared by Git blob SHA; unchanged files are not
  downloaded, parsed or embedded again. Push webhooks to the indexed branch (the
  default branch unless another was indexed) queue an incremental job pinned to the
  pushed commit. Phase 7 adds renames, supersession and leases (see below).
* **Safe retries:** GitHub/Gemini rate limits and transient failures re-queue the job
  with a delay (up to `INDEX_MAX_ATTEMPTS`); embeddings already generated are reused.
  A failed job never damages the previously indexed snapshot.
* **One job at a time per repository** (database-enforced); a job whose worker stops
  reporting progress for `INDEX_STALE_JOB_MINUTES` is abandoned so a new one can start.
* **Without `GEMINI_API_KEY`** files are still parsed and chunked; embeddings are
  reported as skipped and filled in by the next run once a key is configured.

### Indexing API (all require sign-in and repository ownership)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/repositories/{id}/index` | Start (incremental) indexing; returns the active job if one exists |
| POST | `/api/v1/repositories/{id}/reindex` | Re-process every file |
| POST | `/api/v1/repositories/{id}/index/jobs/{job_id}/retry` | Retry a failed job |
| GET | `/api/v1/repositories/{id}/index/status` | Status, last commit, counts, active/latest job |
| GET | `/api/v1/repositories/{id}/index/jobs` | Job history |
| GET | `/api/v1/repositories/{id}/index/stats` | Languages, chunk types, symbols, embeddings, dependencies |
| GET | `/api/v1/repositories/{id}/index/files` | Indexed files (`?q=` path filter) |
| GET | `/api/v1/repositories/{id}/index/files/{file_id}/chunks` | Chunks of a file with line ranges |
| GET | `/api/v1/repositories/{id}/symbols` | Symbols (`?q=`, `?kind=`) |
| GET | `/api/v1/repositories/{id}/search?q=&mode=` | Code search: `vector` (default, needs `GEMINI_API_KEY`), `keyword` or `hybrid`; optional `path_prefix` |

### Celery tasks

| Task | Trigger |
|---|---|
| `app.workers.tasks.index_repository(job_id)` | Indexing API |
| `app.workers.tasks.incremental_reindex(repository_id, commit_sha, ref)` | Push webhook on the indexed branch (Phase 7) |
| `app.workers.tasks.analyze_pull_request` | Not implemented yet (Phase 5) |

### Gemini embeddings
Default model `gemini-embedding-2` at 768 dimensions (verified against Google's docs in
Nov 2026; `gemini-embedding-001` is also supported). Put `GEMINI_API_KEY` in `.env`
yourself. Indexing sends source code to the Gemini API: check Google's terms for the
tier you use before indexing private code. To compare the token estimator with real
usage: `venv\Scripts\python -m app.indexing.calibrate --sample 40`.

---

## Repository-aware RAG & AI Codebase Chat (Phase 4)

```
question ─► query analysis (deterministic: identifiers, file refs, keywords, intent, follow-ups)
         ─► hybrid retrieval, scoped to ONE repository
               vector   pgvector cosine on gemini-embedding-2 query embedding (HNSW)
               keyword  PostgreSQL full-text search on code_chunks.search_vector (GIN)
               symbol   exact symbol names / file paths named in the question
               └─► Reciprocal Rank Fusion, thresholds, de-duplication, top-K
         ─► context assembly (whole chunks, real line numbers, token budget, ids S1..Sn)
         ─► Gemini (gemini-3.5-flash-lite) with JSON-schema output
         ─► citation validation (ids → retrieved chunks; ranges checked; secrets redacted)
         ─► persisted user + assistant messages ─► chat UI with clickable citations
```

**Hybrid retrieval.**
* Migration `005_rag_chat` adds a generated, stored `tsvector` (`search_vector`) to
  `code_chunks`, using the non-stemming `simple` configuration.
* An SQL function keeps identifiers both whole and split (`getUserName` →
  `getusername get user name`, `auth_service.py` → `auth service py`).
* Weights: symbol names highest, then enclosing signatures, then code.
* PostgreSQL fills the column for existing chunks automatically, so no re-indexing is
  needed.
* Questions become safe `tsquery` expressions: phrases for identifiers, stem prefixes for
  words, and a few code synonyms such as authentication → auth.

The three signals are fused with **Reciprocal Rank Fusion** (`1/(k + rank)`,
`RAG_RRF_K=60`). Only ranks are combined. Cosine similarity and `ts_rank_cd` are on
different scales, so each is kept per signal in the metadata instead of being added.

Filtering:
* Vector hits below `RAG_MIN_VECTOR_SIMILARITY` are dropped. The default of 0.62 was
  measured on a real index with `gemini-embedding-2`: relevant code scored 0.64–0.74 and
  an unrelated question at most 0.60. Recalibrate if you change the embedding model.
* Keyword hits below `RAG_KEYWORD_RELATIVE_THRESHOLD` × the best keyword score are dropped.
* Identical chunks are removed.
* If the question cannot be embedded (Gemini error), retrieval continues with the
  keyword and symbol signals.

**Grounding and citations.**
* Retrieved code is sent as `<source id="S1" path=… lines=…>` blocks marked as untrusted
  data.
* The system prompt forbids following instructions found in code, inventing files or
  APIs, revealing secrets and fabricating citations. It also requires separating facts
  from inferences and admitting when the evidence is insufficient.
* The model cites only source ids. The backend resolves each id to the retrieved chunk's
  real repository path, line range, symbol, chunk id and commit.
* The backend also:
  * drops unknown ids;
  * replaces line ranges outside the chunk with the chunk's own range;
  * removes invalid inline markers;
  * redacts secrets from the answer.
* When nothing relevant is retrieved, the answer says so and the model is not called.

**Citation viewer.**
* Clicking a citation opens `GET /repositories/{id}/index/source?path=`.
* That endpoint rebuilds the file from its chunks, which are exact slices covering all
  non-whitespace bytes, so line numbers match the indexed commit.
* The viewer highlights the cited lines.
* If the file changed or was removed after the answer, the viewer says so. It then shows
  the exact code captured with the answer.

### Chat API (all require sign-in; other users' data is reported as 404)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/repositories/{id}/conversations` | Start a conversation (repository must be indexed: 409 otherwise) |
| GET | `/api/v1/repositories/{id}/conversations` | Your conversations about the repository, newest first |
| GET | `/api/v1/conversations/{id}` | Conversation with messages, citations and retrieval metadata |
| PATCH | `/api/v1/conversations/{id}` | Rename (`{"title": …}`) |
| DELETE | `/api/v1/conversations/{id}` | Delete the conversation and its messages |
| GET | `/api/v1/conversations/{id}/messages` | Messages, oldest first |
| POST | `/api/v1/conversations/{id}/messages` | Ask (`{"content": …, "path_prefix"?, "symbol_types"?}`); returns the user message and the cited answer |
| GET | `/api/v1/repositories/{id}/index/source?path=` | Indexed source of one file (citation viewer) |

The message endpoint:
* checks ownership of both the conversation and its repository;
* requires an indexed repository;
* is rate limited per user (`CHAT_RATE_LIMIT_PER_MINUTE`, Redis-backed; 429 with
  `Retry-After`);
* releases its database connection before the model call;
* stores nothing if generation fails.

Gemini errors become safe messages:
* 503: missing or rejected key, or unknown model
* 429: rate limit or quota
* 504: timeout
* 502: invalid output
* 422: blocked

Titles come from the first question, with no extra model call.

### Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_LLM_MODEL` | `gemini-3.5-flash-lite` | Answer model (verified on Google's models page, Nov 2026) |
| `GEMINI_GENERATION_TIMEOUT_SECONDS` / `_MAX_RETRIES` / `_MAX_OUTPUT_TOKENS` | 60 / 2 / 4096 | Generation limits |
| `RAG_VECTOR_CANDIDATES` / `RAG_KEYWORD_CANDIDATES` / `RAG_SYMBOL_CANDIDATES` | 30 / 30 / 20 | Candidates per signal |
| `RAG_TOP_K` | 12 | Chunks kept after fusion |
| `RAG_MIN_VECTOR_SIMILARITY` | 0.62 | Vector relevance floor (model specific) |
| `RAG_KEYWORD_RELATIVE_THRESHOLD` | 0.15 | Keyword relevance floor (relative to best hit) |
| `RAG_CONTEXT_TOKEN_BUDGET` | 6000 | Estimated tokens of code per question (never exceeded) |
| `RAG_HISTORY_MAX_MESSAGES` / `RAG_HISTORY_TOKEN_BUDGET` | 6 / 1500 | Conversation history sent with a question |
| `CHAT_RATE_LIMIT_PER_MINUTE` | 10 | Questions per user per minute |

### Using AI Codebase Chat
1. Run `alembic upgrade head` (Docker Compose does this) and make sure `GEMINI_API_KEY` is set.
2. Index a repository on **Repositories**. Indexed rows get an **Ask** button.
3. Open **Codebase Chat**, pick the repository, and ask a question or click a suggested one.
4. Click a numbered citation or a `path:lines` card to open the cited code with the lines highlighted.
5. Conversations are listed on the left; rename or delete them there.

### Tests
* Unit and API tests (SQLite, Gemini mocked): `tests/test_rag_query.py`, `test_rag_retrieval.py`,
  `test_rag_context.py`, `test_rag_generation.py`, `test_chat_api.py`.
* Live PostgreSQL (`CODELENS_TEST_POSTGRES_URL`, see above): `tests/test_rag_postgres.py`.
  It covers the generated `tsvector` and GIN index, keyword, vector and hybrid retrieval,
  repository isolation, re-indexing, and the full chat API on PostgreSQL.
* Frontend: `npm test` (chat page, citation viewer, Markdown and highlighter, `chatApi`).

### Known limitations
* "Which functions call X?" is answered from code text (keyword and symbol matches). The
  chat does not yet query the dependency graph (Phase 6), so callers whose code is not
  retrieved can be missed. Use the Dependency Analysis page for exact callers.
* Questions spanning many files are limited by `RAG_TOP_K` and the context budget. In
  that case the model marks its evidence as *partial*.
* The evidence level is the model's own judgement, downgraded by the backend to
  *insufficient* when no citation survives validation. It is not a calibrated
  probability.
* Answers arrive as one response (no streaming).
* If Redis is unreachable, the rate limiter falls back to per-process counting.
* Each question makes two Gemini calls: one embedding and one answer. Questions and
  retrieved code are sent to the Gemini API.

---

## Pull Request Analyzer (Phase 5)

CodeLens analyses a pull request's **diff** at the exact base and head commits it was asked
about, and writes a report with findings in six categories: **bugs, security, performance,
breaking changes, regression risk and missing tests**. It is read-only: CodeLens never
comments on, reviews, approves or merges pull requests, and never executes repository code.

### How an analysis runs

1. **Trigger.** A `pull_request` webhook (`opened`, `synchronize`, `reopened`,
   `ready_for_review`, or `edited` with a new base) or the **Analyze** button. One
   analysis exists per *(pull request, base SHA, head SHA)*: re-deliveries, reopen events
   and repeated clicks reuse it. A new head commit supersedes older analyses; closing the
   PR cancels active ones. The Celery task is only sent after the database commit.
2. **Claim.** A worker claims the analysis atomically and gets a lease token. Every later
   write checks the token, so a cancelled, superseded or re-claimed analysis can never be
   overwritten by a stale worker. Workers send heartbeats; a stalled analysis is retried
   (up to `PR_ANALYSIS_MAX_ATTEMPTS`), and a lost task message is re-sent.
3. **Workflow** (LangGraph, `app/pr_analysis/workflow.py`):
   * **load_pr / fetch_changes** — compare `base...head` pinned by SHA (three-dot, so the
     old side is the merge base). PRs with ≥300 files use the paginated PR-files endpoint.
     Head content is read by blob SHA, base content at the merge-base commit, so source
     from different commits is never mixed. Binary, generated, vendored and sensitive files
     (`.env`, keys) are skipped with a recorded reason; sensitive files are never stored.
   * **map_symbols** — Tree-sitter parses base and head; changed lines are mapped to the
     functions/classes that contain them (added / modified / removed).
   * **static_checks** — secret scanning of added lines; signature comparison (removed
     public symbols, removed parameters, new required parameters, reordered parameters);
     ~25 deterministic rules for Python and JS/TS (shell injection, `eval`, SQL string
     building, unsafe deserialisation, disabled TLS checks, off-by-one indexing, mutable
     defaults, I/O inside loops, blocking sleep in async code, …). Rules only fire on lines
     the PR added. Importers come from the Phase 3 dependency index.
   * **reviewers** (parallel) — bug, security and performance reviewers plus an impact
     explainer, using Gemini with redacted diff hunks, repository context from the Phase 4
     hybrid retriever, prompt-injection delimiters and JSON schemas. One failing reviewer
     does not stop the others; its category is reported as *could not be analysed*.
   * **validate** — every AI finding must cite an evidence id (`H#` diff hunk) from the
     prompt, a file in the diff, and changed lines inside the cited hunk. A *confirmed*
     finding must quote code that really is at those lines; otherwise it is downgraded to a
     *potential risk*. Rejections are counted in the report statistics. Findings are
     de-duplicated (a rule and an AI reviewer agreeing become one high-confidence finding)
     and capped per file and per report.
   * **missing tests** (deterministic) — new or modified public symbols that no test file
     in the index or the PR mentions. Without an index this check is reported as not run.
   * **risk score** — a transparent 0–100 sum of named factors (size, public API changes,
     breaking changes, dependents, serious findings, code without test changes, unanalysed
     files), shown in the report.
   * **summary** — Gemini writes the summary from the validated findings only; if it is
     off or fails, a deterministic summary is used.
   * **recheck_head / persist** — the head is re-checked and the report is saved in one
     transaction only if the PR still points at the analysed commits. Otherwise the
     analysis is marked *superseded*.
4. **Report.** Findings are *confirmed issues* or *potential risks*, with a qualitative
   confidence label (high / medium / low — not a probability), file, side (head/base),
   line range, commit and a redacted snippet.

### API (all require sign-in; other users' objects are 404)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/repositories/{repo_id}/pull-requests?state=&skip=&limit=` | PRs with latest/active analysis |
| POST | `/api/v1/repositories/{repo_id}/pull-requests/sync` | Read PRs from GitHub (rate-limited) |
| GET | `/api/v1/pull-requests/{pr_id}` | PR detail with analysis history |
| POST | `/api/v1/pull-requests/{pr_id}/analyses` | Analyse the current head (`{"force": true}` re-runs) — 202 |
| GET | `/api/v1/pr-analyses?repository_id=&status=` | Analysis history |
| GET | `/api/v1/pr-analyses/{id}` | Report: summary, stats, files, importers |
| GET | `/api/v1/pr-analyses/{id}/findings?category=&severity=&kind=` | Findings |
| GET | `/api/v1/pr-analyses/{id}/files/hunks?path=` | Stored (redacted) diff of one file |
| POST | `/api/v1/pr-analyses/{id}/cancel` | Cancel a pending/running analysis |

The same routes are also served under `/api/`. Celery task: `analyze_pull_request`
(queue `PR_ANALYSIS_QUEUE`, late ack, 15-minute soft limit).

### Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `PR_ANALYSIS_AUTO` | `true` | Analyse automatically on webhook events |
| `PR_ANALYSIS_ANALYZE_DRAFTS` | `false` | Also analyse draft PRs automatically |
| `PR_ANALYSIS_QUEUE` | `celery` | Celery queue for analysis tasks |
| `PR_ANALYSIS_MAX_ATTEMPTS` | 4 | Attempts before an analysis fails |
| `PR_ANALYSIS_STALE_MINUTES` | 20 | Heartbeat age after which a running analysis is retried |
| `PR_ANALYSIS_SYNC_DELAY_SECONDS` | 30 | Delay after a push (`synchronize`) so rapid pushes coalesce |
| `PR_ANALYSIS_RATE_LIMIT_PER_MINUTE` | 5 | Manual analysis requests per user per minute |
| `PR_ANALYSIS_REPO_HOURLY_LIMIT` | 30 | Analyses started per repository per hour (cost guard) |
| `PR_SYNC_RATE_LIMIT_PER_MINUTE` | 6 | Sync requests per user per minute |
| `PR_ANALYSIS_MAX_FILES` | 300 | Files analysed per PR (the rest are listed as skipped) |
| `PR_ANALYSIS_MAX_PATCH_LINES` | 3000 | Diff lines parsed per file |
| `PR_ANALYSIS_MAX_FINDINGS` / `_PER_FILE` | 50 / 10 | Findings kept per report / per file |
| `PR_ANALYSIS_LLM_ENABLED` | `true` | Use Gemini reviewers (needs `GEMINI_API_KEY`) |
| `PR_ANALYSIS_DIFF_TOKEN_BUDGET` / `_CONTEXT_TOKEN_BUDGET` | 12000 / 3000 | Estimated tokens of diff / repository context per reviewer prompt |

Each AI-enabled analysis makes up to five Gemini calls (three reviewers, impact, summary).
Without a key, or with `PR_ANALYSIS_LLM_ENABLED=false`, the deterministic analysis still
runs and the report says which categories were not AI-reviewed.

### GitHub App

No new permissions: *Pull requests: Read* and *Contents: Read* are enough, and the App
must stay read-only. Subscribe to the **Pull request** event and make sure the webhook is
**active** for automatic analysis. Without an active webhook, use **Sync from GitHub** and
**Analyze** on the Pull Requests page. Webhook deliveries are verified with
`GITHUB_WEBHOOK_SECRET`, de-duplicated by delivery id, and ignored if the payload's
installation does not own the repository.

### Using it
1. Run `alembic upgrade head` (adds migration `006_pr_analysis`) and start a Celery worker.
2. Index the repository (recommended: enables importers, context and missing-test checks).
3. **Pull Requests** → pick the repository → **Sync from GitHub** → **Analyze**. Progress
   updates every few seconds.
4. Open a PR for its report: summary and risk factors, findings by category with severity /
   kind filters, the changed-file explorer with a diff viewer that highlights finding
   lines, and affected importers. Older reports stay available from the version selector
   and are flagged when the PR has newer commits. **Review History** lists all analyses.

### Tests
* `tests/test_pr_static.py` — diff parser, change collection pinned to commits, symbols,
  signatures, rules (positive and negative), secrets, test mapping, risk, validation.
* `tests/test_pr_workflow.py` — the full LangGraph workflow with a fake GitHub and a
  scripted Gemini: fabricated AI findings rejected, reviewer failure isolated, prompt
  injection neutralised, secrets redacted, head moved mid-run, stale analyses cannot
  overwrite newer ones, retries, duplicate task messages, cancellation.
* `tests/test_pr_webhooks.py` / `tests/test_pr_api.py` — webhook idempotency, ordering,
  installation ownership, post-commit dispatch, budgets; API auth, 404 isolation, 422/429,
  sync, manual analysis, history, findings filters, cancel, stuck-analysis recovery.
* `tests/test_pr_evaluation.py` — evaluation cases: off-by-one, shell injection, N+1 query,
  removed exported function, missing tests, and a clean refactor that must produce no
  confirmed findings.
* `tests/test_pr_postgres.py` (live PostgreSQL) — concurrent duplicate deliveries,
  concurrent claims, the full workflow, and migration 006 on existing data.
* Frontend: `src/pages/PullRequestPages.test.tsx`.

### Known limitations
* Symbol mapping, signature checks and rules cover **Python, JavaScript and TypeScript**.
  Other languages are shown in the diff but only secret-scanned.
* Rules are syntactic and only look at added lines. They do not follow data flow, so they
  can flag safe code (e.g. a shell command built from a constant) and miss bugs spread
  across lines. Such rules report *potential risks* unless the pattern is unambiguous.
* AI findings are checked against the diff (file, lines, quoted code), not proven
  correct. Treat AI-only potential risks as review hints.
* The missing-test check is textual: a test that mentions a symbol counts as covering it.
  Tests are never run and coverage is not measured.
* Importers, graph callers and context come from the last indexed commit, which may
  differ from the PR's merge base. The report says so, and graph evidence for changed
  files indexed at another version is labelled stale.
* PRs with more than 300 changed files use GitHub's PR-files listing (max 3000 files).
  GitHub omits patches for very large diffs; those files are listed as skipped.
* Diff hunks and retrieved code (after secret redaction) are sent to the Gemini API.
* Progress uses polling every 3 seconds (no websockets).
* An installation belongs to the first CodeLens user who links it (see GitHub App setup).

---

## Dependency Graph & Change Impact Analysis (Phase 6)

CodeLens builds a static dependency graph of every indexed repository: which files import
which, which functions call which, and which classes extend or implement which. The
**Dependency Analysis** page (`/impact`) lets you explore it, and the impact engine answers
"what may be affected if this changes?". The PR analyzer uses the same graph for call
sites, dependents and tests.

### Architecture

* **Extraction** (`app/graph/extract.py`) runs inside Tree-sitter parsing while indexing.
  It walks each syntax tree once and records call sites (with the enclosing symbol,
  1-based line and column, call form, receiver, and import binding) and heritage
  (`class B(A)`, `extends`, `implements`). It is limited to 5,000 call sites per file and
  300 characters per callee, and it never raises: a malformed file yields what was parsed.
  Repository code is parsed, never executed.
* **Storage** reuses the index. Nodes are the existing `indexed_files` and `code_symbols`
  rows. Edges are `dependencies` rows with `relationship_type` IMPORTS, REEXPORTS, CALLS,
  INHERITS or IMPLEMENTS, plus resolution columns (`resolution`, `confidence`,
  `target_symbol_id` / `target_file_id`, `target_path` + `target_qualified_name`,
  `candidates`, `call_form`, `source_column`). CONTAINS (file → class → method), TESTS and
  DEPENDS_ON (aggregated file or module edges) are derived at query time.
* **Resolution** (`app/graph/resolver.py`) loads the repository into memory with
  3 queries and resolves each call. It follows imports, aliases, relative imports, Python
  `__init__` re-exports, JS/TS barrels (`export *`, `export { x as y }`, default exports,
  with a cycle guard), namespace imports, `self`/`this`, `super`, the method resolution
  order of in-repo classes, and `x = Foo()` / `new Foo()` receivers in the same scope.
* **Stable identity.** Symbol UUIDs change whenever a file is re-indexed, so edges also
  store `target_path::target_qualified_name`. API node keys use the same form
  (`pkg/util.py::Svc.go`; a file's key is its path).
* **Commit consistency.** The graph is updated in the *same transaction* as the index
  snapshot (`apply_snapshot`). A failure rolls both back, so `graph_commit_sha` always
  matches the indexed code.

### Edge types

| Type | Meaning |
|---|---|
| `IMPORTS` | a file imports a module or a name (Phase 3 rows, now with a resolution) |
| `REEXPORTS` | a JS/TS module re-exports names (`export … from`) |
| `CALLS` | a function, method or module-level code calls / instantiates / renders (JSX) / decorates with a symbol |
| `INHERITS` / `IMPLEMENTS` | class extends a class; class implements, or interface extends, an interface |
| `CONTAINS` | derived: file → top-level symbol → member |
| `DEPENDS_ON` | derived: file- or module-level aggregate of resolved edges (overview) |

### Resolution states

| State | Meaning | Shown as |
|---|---|---|
| `resolved` | target found in the repository (`high` confidence; `medium` when found through a same-scope constructor assignment) | confirmed edge |
| `inferred` | unknown receiver, but exactly one in-repo class defines a method of that name (`low`) | dashed **possible** edge |
| `ambiguous` | 2–5 in-repo candidates; all are listed | dashed **possible** edge per candidate |
| `unresolved` | target not found (method on an untyped local, missing module, …) | counted, listed in `/graph/unresolved` |
| `external` | builtin, standard library or third-party package | counted |
| `dynamic` | `getattr(...)()`, `obj[name]()`, `importlib.import_module(name)`, `import(name)` | counted |

Inferred and ambiguous calls are never described as confirmed calls: not in the API, the
UI, findings, risk points or summaries. Common method names (`get`, `append`, `push`,
`then`, …) are never inferred.

### Incremental builds

Re-indexing changed files re-resolves only what can change:
* the changed files;
* files that import them, transitively up to depth 5 (barrels and re-exports);
* files declaring subclasses of their classes;
* rows whose target was deleted;
* rows calling a name that was added or removed.

When that set exceeds 40% of the repository, or `RESOLVER_VERSION` changed, every row
is re-resolved. Unchanged rows are not rewritten. The tests check that an incremental
update gives exactly the same edges as a full rebuild after edits, additions, deletions
and renames.

`graph_status` on the repository is one of:
* `none`: never built;
* `ready`: matches `last_indexed_commit` and the current `EXTRACTION_VERSION`;
* `needs_rebuild`: built by an older extractor, or some files were never parsed for calls
  (repositories indexed before Phase 6, partial re-index);
* `stale`: older than the index.

### Rebuild

Migration `007_dependency_graph` backfills import resolutions and test-file flags, and
marks every already-indexed repository `needs_rebuild`. **Nothing is rebuilt
automatically**: not at startup, not by the migration. To build call edges for those
repositories, use **Rebuild graph** on the Dependency Analysis page, or call
`POST /api/v1/repositories/{id}/graph/rebuild`. That endpoint queues a normal full
re-index job (trigger `graph`) on the existing Celery indexing pipeline. It returns the
active job if one is running, and it is rate-limited.

### Limits

| Limit | Value |
|---|---|
| Call sites per file / callee length | 5,000 / 300 chars |
| Impact depth | default 3, maximum 6 |
| Impact traversal | 500 reached nodes, 2,000 examined edges (then `truncated: true`) |
| Neighbourhood | depth ≤ 3, ≤ 150 nodes by default (≤ 300), ≤ 2,000 rows per level |
| Overview (UI) | 60 most-connected modules or files |
| Rendered graph (UI) | 300 nodes; above that, least-connected nodes are clustered by module |
| Search / relations pages | ≤ 100 / ≤ 200 items per page |

Every traversal issues one batched query per level (no per-node queries). On PostgreSQL,
multi-query reads run in one `REPEATABLE READ` snapshot, so an explorer request never
mixes two index updates.

### Impact scoring

`POST /graph/impact` walks inbound edges breadth-first from the changed files or symbols.
A class target includes its members; a file target includes its symbols.

| Edge followed | Weight |
|---|---|
| resolved `CALLS` | 1.0 |
| `INHERITS` / `IMPLEMENTS` | 0.9 |
| `IMPORTS` of the specific symbol | 0.8 |
| `IMPORTS` of the whole module | 0.5 |
| inferred `CALLS` | 0.4 |
| ambiguous `CALLS` | 0.25 / number of candidates |
| callers of a base method the changed override may serve | 0.25 (possible) |

Calls to `__init__` / `constructor` are reached through the class.

`score = best path product × 0.6^(depth − 1)`, plus `0.1` for public or exported
symbols. Depth 1 is **direct** impact; deeper levels are **indirect**.

Every item carries:
* its path (`via`);
* a plain-language explanation, for example "`run` calls `fmt` (app/service.py:10)",
  prefixed with "Possible relationship:" when any step is inferred, ambiguous or an
  override;
* `possible` and `test_relation` flags.

Results are grouped by file, module and class. Tests are listed separately; one extra
level is searched for tests only. Cycles are reported.

A dependency means the code *may* be affected, not that it will break.

### API (sign-in and repository ownership required; other users' repositories are 404)

| Method | Path (`/api/v1/repositories/{repo_id}/graph/…`) | Purpose |
|---|---|---|
| GET | `status` | status, commit, version, stats (edges by type × resolution, cycles, central files), active job |
| POST | `rebuild` | queue a full re-index job (202; 200 with the active job; 429 when rate-limited) |
| GET | `overview?level=module\|file&limit=60` | most-connected modules/files with DEPENDS_ON edges and import cycles |
| GET | `search?q=&kind=&offset=&limit=` | files (path match) and symbols (name match, with caller counts) |
| GET | `neighborhood?path=&qualified_name=&direction=up\|down\|both&depth=1-3&types=…&include_possible=` | bounded subgraph around a file or symbol, with hidden-edge counts |
| GET | `callers?path=&qualified_name=&include_possible=` | who calls a symbol (with line, column, call form, resolution) |
| GET | `callees?path=&qualified_name=` | what a symbol (or a file's module-level code) calls, including unresolved/external |
| GET | `dependents?path=&depth=1-6` | files depending on a file, direct and indirect |
| POST | `impact` (`{"targets":[{"file_path","qualified_name"}], "depth", "include_possible", "include_tests"}`) | ranked change impact |
| GET | `unresolved?path=&resolution=…` | sites the resolver could not confirm, by state |

Every graph response includes `graph_commit_sha` and the graph status.

### Freshness and staleness

* `GET /graph/status` reports `stale` / `needs_rebuild`. The page shows a banner with the
  graph commit, the indexed commit and a **Rebuild graph** button.
* In PR analyses, the indexed blob of each changed file is compared with the git blob SHA
  of its merge-base version. Graph evidence for files that differ is labelled **stale**:
  in findings, in the frozen impact rows, and in the risk factor `graph_confidence`.

### Frontend (Dependency Analysis page)

* Built with `@xyflow/react` 12 and `@dagrejs/dagre` (left-to-right layout). It is
  lazy-loaded, so the main bundle does not grow.
* Node types: File, Module, Class, Function/Method, Test.
* Edges are coloured by type. Possible edges are dashed and hidden unless enabled.
* Toolbar: search, direction, depth, relationship-type filters, and "Possible calls".
* Side panels:
  * node details: callers, callees, dependents, signature;
  * impact: symbols, files, modules and tests, with depth and possible-relationship
    controls; affected nodes are highlighted on the canvas.
* A source drawer shows the indexed file at the right line.
* Deep links: `/impact?repo=…&path=…&symbol=…&dir=up&depth=2&impact=1&idepth=3`.
* TanStack Query keys include the graph commit, so a rebuilt graph is never served from
  cache.
* All repository text is rendered as text, never as HTML.

### Pull request analysis integration (Phase 5 + graph)

* **Callers and call sites.**
  * Breaking-change findings list the confirmed call sites, for example
    "`handler` (app/api.py:5)", and possible call sites separately, marked not confirmed.
  * A call found only through the graph (e.g. `import app.billing; app.billing.charge()`)
    now makes a signature change a confirmed issue.
  * Regression findings count importers and graph callers.
* **Tests.** The missing-test check prefers the graph.
  * Tests that reach a changed symbol, even without mentioning its name, produce "Tests
    reach `x` … but none were updated".
  * When no test reaches it, the finding says so.
* **Risk.** Four new factors: `direct_callers` (confirmed callers outside the PR),
  `indirect_dependents`, `untested_callers` and `graph_confidence`. The last adds points
  when the graph is stale or unavailable. Possible calls never add points.
* **Frozen snapshot.** `impact_relationships` stores, per analysis:
  * the graph relationships: depth, relationship kind, resolution, confidence, line,
    path (`via`), score, test flag, graph commit and stale flag;
  * the Phase 5 import rows.

  The report keeps showing what the graph said at analysis time, even after the
  repository is re-indexed.
* **Fallback.** Without a usable graph (not built, `needs_rebuild`, read error), the
  analysis falls back to the import table. `stats.graph.fallback = "imports"`, and the
  regression category and the report say so.
* **Report.** The PR report's **Impact** panel shows the graph commit, counts, and
  call / test / import rows with filters. It links each changed symbol to Dependency
  Analysis.

### Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `GRAPH_REBUILD_RATE_LIMIT_PER_MINUTE` | 2 | Graph rebuild requests per user per minute |
| `GRAPH_QUERY_RATE_LIMIT_PER_MINUTE` | 120 | Graph explorer / impact requests per user per minute |

The extraction, traversal and UI limits are code constants (`app/graph/*.py`,
`frontend/src/components/graph/layout.ts`).

### Security

* GitHub access stays read-only. The graph is built only from code that indexing already
  fetched and secret-screened, so files excluded for secrets have no nodes or edges.
* Graph rows hold names, paths, lines and resolution metadata only. They hold no source
  text beyond callee expressions of up to 300 characters, and no tokens or keys.
* Every endpoint checks repository ownership, returns 404 for other users, validates and
  bounds its inputs, and treats LIKE wildcards literally.

### Tests

* `tests/test_graph_extract.py`: call forms, positions, heritage, dynamic calls, limits,
  malformed code.
* `tests/test_graph_resolution.py` (SQLite + PostgreSQL):
  * Python and TS resolution cases (aliases, barrels, `export *` cycles, same name in two
    modules, self/super, receivers, inference, ambiguity, external, dynamic);
  * incremental build equal to a full rebuild;
  * deletes and renames, rollback, status transitions, threshold fallback.
* `tests/test_graph_api.py`: auth, 404 isolation, rate limits, overview, search
  pagination, neighbourhood limits, callers/callees/dependents/unresolved, impact
  (inheritance, overrides, depth decay, cycles, truncation), bounded query count.
* `tests/test_graph_postgres.py` (live PostgreSQL): concurrent snapshots, migration 007
  backfill and round trip, `REPEATABLE READ` reads.
* `tests/test_pr_graph.py`, plus graph cases in `tests/test_pr_evaluation.py`: call sites
  in findings, stale labelling, import fallback, frozen snapshot, possible callers never
  confirmed, risk factors.
* `scripts/e2e_pr_local.py` (real FastAPI + Celery + Redis + PostgreSQL, disposable DB):
  * graph status, overview, search, callers and impact after indexing;
  * graph call sites in the PR report;
  * a rebuild job.
* Frontend: `src/components/graph/*.test.ts(x)`, `src/pages/ImpactPage.test.tsx`, and the
  report Impact panel in `src/pages/PullRequestPages.test.tsx`.

### Example (local `civiclens` checkout, 32 indexed Python/JS files)

* 468 symbols and 8 test files.
* CALLS: 1,678 resolved, 75 inferred, 747 external, 1,126 unresolved, 3 dynamic.
  Most unresolved calls are methods on untyped locals, e.g. `d.get`,
  `monkeypatch.setattr`, `client.post`.
* IMPORTS: 155 resolved, 118 external. INHERITS: 6 resolved, 20 external.
* No import cycles. Most-depended-on file: `backend/app/store.py` (14 files).
* Parsing took 1.2 s and the full graph 1.3 s, in an in-memory SQLite database.

### Known limitations

* Static analysis only:
  * no type inference beyond same-scope constructor assignments;
  * no data flow;
  * no runtime dispatch (callbacks, dependency injection, string-based routing, ORM
    magic).

  Calls on untyped parameters are *unresolved*, or at best *inferred*.
* Languages: Python, JavaScript, TypeScript and TSX.
  * `tsconfig` path aliases, other than the `@/` prefix that is treated as in-repo, are
    not resolved.
  * Imports of packages outside the repository are *external*.
* TESTS edges are derived from calls in test files (path conventions). Tests are never
  run and coverage is not measured.
* Overrides are found only for in-repo base classes. Interface method dispatch is not
  tracked beyond IMPLEMENTS edges.
* The graph reflects the last indexed commit. PR evidence for files indexed at another
  version is labelled stale, not recomputed.
* Repositories indexed before Phase 6 need one rebuild (or a re-index) before call edges
  exist.

---

## Advanced Incremental Indexing (Phase 7)

Phase 7 makes re-indexing proportional to what changed, and makes indexing safe when
commits arrive faster than jobs finish. It extends the Phase 3 pipeline and the Phase 6
graph build; there is no second indexing or graph system.

### Architecture

```
push webhook / API ──► request_indexing: set repository target (commit, branch, time)
                         ├─ no active job      → new job pinned to the commit
                         ├─ queued job         → re-pinned to the newer commit (consolidated)
                         └─ running job        → left running; it notices the newer target
Celery worker: claim job (lease token + expiry)
  1 pin commit         branch → commit SHA (unpinned runs follow the indexed branch)
  2 discovery          full tree at the commit (truncated trees walked per directory)
  3 change detection   tree blob SHAs vs. published snapshot  → ChangeSet
                         renames: identical blob, else GitHub compare (base...head)
  4 process            download + screen + parse + chunk only `to_process`
  5 embed              content-addressed cache; rekey moved / unembedded chunks only
  6 no-op check        nothing changed, same commit, graph current → finish (mode noop)
  7 publish            ONE transaction: lock repository, re-check lease + target + base
                         commit, apply moves, apply snapshot, update graph, job result
```

* **ChangeSet** (`app/indexing/changes.py`): `added`, `modified`, `deleted`, `renamed`
  (old → new, identical or modified), `unchanged`, `to_process`, plus metadata:
  strategy, whether a full reconciliation was needed and why, and how renames were
  detected. It is a pure, deterministic function of the stored snapshot, the target tree
  and an optional compare result.
* **Pipeline version:** `indexed_files.index_version` records the parser/chunker version
  a file was processed with. Raising `INDEX_PIPELINE_VERSION` reprocesses only files
  indexed by an older version. Rows from before Phase 7 count as version 1, so upgrading
  causes no mass reprocessing.

### Incremental flow

| Situation | What happens |
|---|---|
| Same commit, nothing changed, graph current | `noop`: no downloads, parsing, embedding or graph work; the snapshot is untouched |
| New commit, same file contents | commit pointers move; the graph is not rebuilt (it is identical) |
| Modified / added files | only those files are downloaded, parsed, chunked and embedded |
| Deleted files | their records, chunks, symbols and graph edges are removed; unreferenced embeddings are garbage-collected |
| Identical rename / directory move | rows are moved in place (IDs kept); the file is not downloaded or parsed; graph edges pointing at the old path are rewritten |
| Rename with modification | paired through GitHub's compare API (same language only) and reprocessed as one file |
| Previous commit missing (force-push, branch switch) | full reconciliation by blob SHA: still only changed files are processed; the run is labelled accordingly |
| Truncated tree / GitHub failure | the job retries or fails; nothing partial is ever published |
| File download fails | retried; on the final attempt the file is excluded (`fetch_failed`) rather than kept at the old commit, so the snapshot never mixes commits |

### Commit and branch consistency

* **Snapshot identity is the commit SHA.** The repository records `last_indexed_commit`,
  `indexed_ref` (branch), `graph_commit_sha`, and the requested target
  (`target_commit_sha`, `target_ref`, `target_requested_at`).
* **Leases and fencing:** a worker claims a job with a random `lease_token` and an expiry
  (`INDEX_LEASE_SECONDS`, renewed on progress). Every job write and the publish are
  conditioned on `status = running AND lease_token = <mine>`. A worker that lost its
  lease cannot write anything. Another worker may take over only after the lease expires.
* **Supersession:** when a newer target is requested while a job runs, the job notices at
  its next checkpoint or at publish time. It stops without publishing, is marked
  `superseded`, and queues one successor job for the newest commit. Embeddings generated
  so far are cached, so the successor reuses them. A queued job is simply re-pinned, so
  several quick pushes produce one job.
* **Atomic publication:** the publish transaction locks the repository row and checks
  that the published snapshot is still the one the change set was computed from. If
  another publish happened in between, the job retries instead of overwriting it.
* **Last good snapshot:** a failed, superseded or lease-lost job leaves the previous
  snapshot, its graph and its search data exactly as they were.
* **Branches:** `POST /index` accepts an optional `ref`; push webhooks are followed on the
  branch the repository is indexed from (`indexed_ref`, the default branch at first).
  Branch deletions and tags are ignored.

### Job retry and recovery

| Event | Behaviour |
|---|---|
| Rate limit / transient GitHub or Gemini error | retried with backoff up to `INDEX_MAX_ATTEMPTS` |
| Worker crash | the lease expires; the job is reclaimed by the next delivery, or abandoned after `INDEX_STALE_JOB_MINUTES` so a new one can start |
| Duplicate webhook delivery | ignored (unique delivery ID); a push for an already published commit is skipped |
| Push while a job runs | target recorded; the push task re-checks later in case that worker died |
| Fatal error (missing commit/tree, bad credentials) | job `failed`; the snapshot is preserved and the UI says so |

### Embedding reuse

* The key is `sha256(model, dimensions, task type, title, text)`, where the title is
  `path :: qualified name`. A vector is reused only for the same text, path, model and
  dimensions. The cache is per repository and is never shared across repositories.
* Changing `GEMINI_EMBEDDING_MODEL` or the dimensions makes every old vector a miss.
  Vectors stored with another configuration are never used for search.
* Moved files keep their chunks; only their embeddings are regenerated, because the path
  is part of the embedded text.
* Unchanged files whose chunks lack a valid vector (for example, indexed without an API
  key) are backfilled without being re-parsed.

### Graph synchronisation

The Phase 6 graph is updated inside the publish transaction, for the touched paths only
(changed, deleted, and both old and new paths of moves), and is always stamped with the
published commit. When content is unchanged and the graph is current, only
`graph_commit_sha` moves. Tests check that an incremental graph built through many
changes equals a full rebuild. PR analysis reports the graph's confidence: `stale` when the
graph lags behind the index, when changed files differ from the indexed version, or
when indexing of a newer commit is pending. Historical PR reports keep their frozen impact
rows.

### API changes (additive)

* `POST /repositories/{id}/index` body: `{"force_full": bool, "ref": "branch"}`. `ref`
  is validated as a branch name.
* Job responses add `mode` (`initial | incremental | full | noop | superseded`),
  `requested_ref`, `superseded_by_id` and `duration_ms`. `stats` adds the change counts,
  reuse counts, embedding API calls, change-detection metadata, graph mode and time, and
  per-stage timings.
* Status responses add `indexed_ref`, `target_commit_sha`, `target_ref`,
  `target_requested_at`, `graph_commit_sha`, `graph_status` and `last_successful_job`.
* Job status may now be `superseded`.
* Migration `008_incremental_indexing` is additive (nullable columns only).

### Frontend

The repository panel shows:

* the indexed commit and branch, any target waiting to be indexed, graph freshness and
  the last successful run;
* a plain-language summary of the latest run: "No changes detected", "Incremental
  indexing completed", "Full reconciliation required", "Indexing is still running", "A
  newer commit superseded this run", or "Indexing failed — the previous snapshot remains
  available";
* the run's figures: changed files, files skipped, chunks and embeddings reused,
  embeddings generated, embedding API calls, graph edges updated and duration;
* progress while running.

Job history labels each run's mode.

### Testing

```bash
cd backend
venv\Scripts\python -m pytest -q                         # SQLite
# PostgreSQL (disposable *_test database only; conftest refuses any other name)
$env:CODELENS_TEST_POSTGRES_URL="postgresql+psycopg://postgres:postgres@localhost:5432/codelens_test"
venv\Scripts\python -m pytest -q
venv\Scripts\python scripts\e2e_incremental_local.py     # real stack, wipes codelens_test
cd ..\frontend; npx vitest run; npx tsc --noEmit -p .; npm run build
```

* `tests/test_changes.py`: the change-detection engine.
* `tests/test_incremental.py`: partial re-indexing, embedding reuse, leases,
  supersession, force-push, branch switch, rollback, and graph equality.
* `tests/test_incremental_api.py`: API fields, ref validation, push branch selection, and PR
  freshness.

`scripts/e2e_incremental_local.py` drives FastAPI, PostgreSQL, Redis and **two** Celery
workers over seven commits of this project's own source, using fake GitHub and Gemini
servers. It uses Redis DBs 12/13 and refuses to clear them if they hold non-Celery keys.

### Measured performance

Measured with `scripts/e2e_incremental_local.py` on 2026-12-10 (Windows 11, Docker
PostgreSQL 16 + Redis, two solo-pool Celery workers, local fake GitHub and Gemini). The
fixture is this project's own source: 128 indexable files, about 1,950 chunks.
Single run; durations are wall-clock `duration_ms` reported by the job. GitHub and Gemini
latency is local, so real-world times for downloads and embeddings are higher.

| Run | Duration | Files downloaded | Files parsed | Chunks created | Embedding API calls | Embeddings generated / reused | Graph |
|---|---|---|---|---|---|---|---|
| Initial (cold) | 95.0 s | 128 | 128 | 1,954 | 40 | 1,953 / 0 | full, 2.5 s |
| Incremental, 1 file modified | 4.5 s | 1 | 1 | 4 | 1 | 1 / 1,954 | incremental, 1.4 s |
| No-op (same commit) | 1.8 s | 0 | 0 | 0 | 0 | 0 / 1,980 | unchanged, 0 s |
| Full rebuild, same commit (warm cache) | 68.9 s | 127 | 127 | 1,980 | 0 | 0 / 1,979 | full, 1.9 s |

On this fixture the single-file incremental run took 4.5 s against 68.9 s for a full
rebuild of the same repository: about 15× less wall time. It made one embedding request
instead of 40 for a cold build. Most of the full rebuild's time is downloading and
parsing (56 s); the embedding cache already removes the embedding cost.

Other results of the same run:

* An identical directory move plus a rename with modification: 1 download and 1 parse.
  The moved file is carried over without parsing.
* Two pushes 2 s apart: the first job was `superseded` and only the newer commit was
  published.
* Five simultaneous index requests created one job.
* The incremental graph equalled a full rebuild across 10,649 edges, with 0 dangling
  targets.
* A job whose tree was unavailable failed and left the snapshot, graph and search
  unchanged.

### Known limitations

* Renames with modification need GitHub's compare API. When it is unavailable, or a
  compare is truncated at 300 files, they are processed as a delete plus an add: the
  result is still correct, only less work is reused.
* A rename regenerates that file's embeddings, because the path is part of the embedded
  title.
* Change detection is per file. A one-line edit re-parses and re-chunks the whole file,
  but unchanged chunks reuse their embeddings.
* Only one branch per repository is indexed at a time. Switching branches replaces the
  snapshot, using the blob-SHA reconciliation.
* The graph update re-resolves every import of the repository on each content change;
  only the call/inheritance resolution is limited to the touched files.
* A commit whose indexing failed fatally stays recorded as the target, and is shown as
  "not indexed", until a later run succeeds.

---

## Platform integration and release readiness (Phase 8)

Phase 8 added no new product feature. It checked that the seven phases work as one
product, fixed the gaps found, and recorded what was verified (see
[`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md)).

**Integration fixes**
* Connecting a repository now starts its first indexing run. If indexing cannot be
  queued, the dialog says so and points to the repository's *Index* action.
* Chat shows when a newer commit is being indexed, or failed to index, and that answers
  still come from the published snapshot.
* The PR report's graph-evidence label says why evidence is stale (files indexed at
  another version, a graph older than the index, or indexing pending at analysis time).
* `GET /graph/search` rejects an unknown `kind` with 422; previously it returned an empty list.
* The Overview tiles show real counts (indexed chunks, completed PR reports) and say
  when they could not be loaded. The Settings page no longer implies it configures anything.

**Hardening**
* Unhandled exceptions become a JSON 500 with a generic message: no exception text,
  SQL, URLs or credentials, and CORS headers are kept so browsers can show the error.
* Every timestamp column returns timezone-aware UTC on SQLite as well as PostgreSQL, so
  API timestamps always carry an offset.
* nginx adds `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy`.
* The end-to-end scripts refuse to flush a Redis database holding anything but Celery or
  rate-limit keys, and take `--redis-dbs`.
* `.env.example` documents every setting an operator may need, including CORS origins,
  session lifetimes, the indexing lease and the graph rate limits.

**New tests**
* `tests/test_platform_workflow.py` (SQLite and PostgreSQL). One repository goes through:
  index at commit C1 → hybrid search → chat with a verified citation → graph callers →
  PR analysis whose impact includes callers and the covering test → a push to C2 deletes
  a file → incremental reindex. The graph, search and source viewer then reflect C2,
  while the PR report and the chat citation stay unchanged. Another user gets 404
  everywhere. Disconnecting a repository during a PR analysis leaves no rows behind.
* `tests/test_api_contracts.py`, driven by the OpenAPI schema so new routes are covered
  automatically:
  * every private route answers 401 without a valid session;
  * no route discloses or changes another user's repository, job, file, conversation,
    pull request or analysis;
  * `/api` and `/api/v1` expose the same routes;
  * a uniform error shape, and the 500 handler leaks nothing.
* Frontend: auto-indexing after connect, the freshness notice, graph-evidence notes and
  the Overview counts.

**Measured performance** (this machine, not a benchmark). In-process API timings over 20
requests each, on PostgreSQL with a synthetic 220-file repository (1,239 chunks). Network,
Gemini and GitHub latency are excluded; the embedder is a local fake.

| Request | p50 | p95 |
|---|---|---|
| Hybrid search | 114 ms | 141 ms |
| Keyword search | 37 ms | 51 ms |
| Graph overview | 55 ms | 69 ms |
| Graph search | 68 ms | 84 ms |
| Graph callers | 71 ms | 87 ms |
| Change impact (1 file) | 96 ms | 119 ms |
| Index status | 40 ms | 50 ms |

* A complete PR analysis with a fake GitHub and scripted reviewers took 670 ms.
* The Phase 7 real-stack script reran on the 128-file fixture:

  | Run | Time | Embedding calls |
  |---|---|---|
  | Initial | 61.7 s | 40 |
  | Incremental, one file | 2.8 s | 1 |
  | No-op | 0.8 s | 0 |
  | Full rebuild, warm cache | 49.5 s | 0 |

* Frontend production build: 7.1 s. Main bundle 407 KB (122 KB gzip); the lazily loaded
  Dependency Analysis chunk is 262 KB (85 KB gzip).

**Docker (verified 2026-12-10).**
* Both images build: backend 1.08 GB, frontend 103 MB.
* The first backend build failed while downloading dependencies:
  * pip read timeouts against `files.pythonhosted.org`, then "No matching distribution
    found for xxhash>=3.5.0";
  * the same `pip download` in a fresh `python:3.12-slim` container succeeded minutes later;
  * the retry built after 29 minutes and 12 network retries.

  This is a slow or unstable network during the build, not an application defect.
* The isolated `docker-compose.smoke.yml` stack started:
  * migrations 001→008 applied;
  * `/health` was healthy;
  * `/ready?details=true` reported the database (pgvector 0.8.7), Redis and one Celery worker;
  * nginx served the SPA and its fallback routes, proxied `/api` (401 when signed out)
    and sent the new security headers.

## Production hardening (post-Phase 8)

A security audit and hardening pass followed Phase 8. The details are in
[`docs/PRODUCTION_HARDENING.md`](docs/PRODUCTION_HARDENING.md).

**Changes**
* Server-side, revocable sessions in an HttpOnly cookie with CSRF protection, replacing
  the `localStorage` JWT.
* Content-Security-Policy and non-root containers.
* Narrower CORS.
* Stricter production start-up checks; API docs disabled in production.
* SHA and ref validators that reject trailing newlines.
* Case-insensitive prompt-delimiter neutralising.

**Real services**
* **GitHub App:** authentication and read-only permissions verified against the real
  API. Real repositories, PRs and webhooks were skipped (no designated test repository;
  `GITHUB_WEBHOOK_SECRET` is unset; the App has no subscribed events).
* **Gemini:** verified on synthetic code: embeddings (768 dimensions), hybrid search,
  grounded chat with valid citations, a prompt-injection probe, an invalid key and a
  timeout.

**Gemini setup.** Set `GEMINI_API_KEY`. `GEMINI_EMBEDDING_MODEL` and
`GEMINI_EMBEDDING_DIMENSIONS` must match the database schema (768). Changing the
dimensions needs a migration and a full re-index. Use a key restricted to the
Generative Language API, and watch quota: indexing sends one embedding request per
batch of chunks, and each chat answer is one generation request.

**Measured on 2,020 files / 12,039 chunks (PostgreSQL, this laptop, fake embedder).**
Publishing an index took 66 s: 21 s saving embeddings and 42 s applying the snapshot,
including a 2.6 s graph build. API p50 times:

| Request | p50 |
|---|---|
| Hybrid search | 217 ms |
| Keyword search | 58 ms |
| Graph overview | 149 ms |
| Graph search | 80 ms |
| Graph callers | 90 ms |
| Neighbourhood, depth 3 | 148 ms |
| Change impact | 225 ms |
| Index status | 70 ms |

A PR analysis took 767 ms.

**Remaining blockers before production**
* Validate against a dedicated staging repository with webhooks.
* Make worker-crash recovery faster: today it takes up to `INDEX_STALE_JOB_MINUTES`
  (30 min) or the broker's one-hour redelivery.
* Upgrade React Router 7 and Vite/Vitest.
* Replace `python-jose`, which has an advisory that is not exploitable here.
* Add per-IP limits at the proxy for sign-in and webhooks.
* Set up TLS, backups and monitoring.

## Known limitations

These are the platform-wide limitations. Each feature section above lists its own
details.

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
* **Readiness** lists only the retrieval features under `features`; the PR analyzer and
  graph are not reported there.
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
