# CodeLens AI — Codebase Intelligence & Pull Request Analyzer

> **Tagline**: Understand Your Codebase. Catch Bugs Before They Ship.  
> **Type**: Full-Stack AI-Powered Developer Intelligence Platform.

---

## Overview

**CodeLens AI** is a production-grade developer platform combining repository AST parsing (Tree-sitter), hybrid retrieval (PostgreSQL full-text search + pgvector 768-dim embeddings), and multi-agent LangGraph workflows to provide:
1. **Codebase Intelligence**: Repository-aware RAG chat whose answers cite exact, backend-validated file/line ranges (and say so when the indexed code is not enough to answer).
2. **Automated Pull Request Analysis**: Deep multi-vector review (bugs, security, performance, breaking changes, regressions, missing tests).
3. **Cross-File Impact & Dependency Graph**: Static call/import analysis mapping ripple effects before merging.
4. **Read-Only Safety**: Strictly zero code alteration or unauthorized commits to connected repositories.
5. **Interactive Demo Mode**: Out-of-the-box preloaded scenarios demonstrating real-world bugs, SQL injection, and breaking changes.

---

## Technology Stack

- **Frontend**: React 18/19, Vite, TypeScript, Tailwind CSS, shadcn/ui design system, React Router, TanStack Query, Axios, Lucide React, React Flow.
- **Backend**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 (async & sync), Alembic.
- **Database & Vectors**: PostgreSQL 16 with `pgvector` extension (768-dimensional `gemini-embedding-2` embeddings) and PostgreSQL full-text search.
- **Async Queue**: Redis & Celery background workers.
- **AI & Analysis**: Google Gemini API, LangChain, LangGraph, Tree-sitter AST parsers.
- **Containerization**: Docker & Docker Compose.

---

## Project Structure

```
codelens-ai/
|-- frontend/               # React + Vite + TypeScript web application
|   |-- src/
|   |   |-- components/     # Layout, Sidebar, Header, UI widgets
|   |   |-- pages/          # Overview, Repositories, Chat, PRs, Impact, Settings
|   |   |-- services/       # Axios API client
|   |   |-- types/          # TypeScript interface contracts
|   |-- Dockerfile
|   |-- package.json
|   |-- vite.config.ts
|
|-- backend/                # FastAPI backend & Celery workers
|   |-- app/
|   |   |-- api/v1/         # Health & REST API routers (auth, repositories, indexing, chat)
|   |   |-- core/           # Pydantic BaseSettings config, security, rate limiting
|   |   |-- indexing/       # Phase 3: discovery, parsing, chunking, embeddings, store
|   |   |-- rag/            # Phase 4: query analysis, hybrid retrieval, context, generation, chat
|   |   |-- database/       # Async/Sync engines & session makers
|   |   |-- models/         # 17 SQLAlchemy models
|   |   |-- schemas/        # Pydantic request/response schemas
|   |   |-- workers/        # Celery task definitions
|   |   |-- main.py         # FastAPI application entrypoint
|   |-- alembic/            # Migrations with pgvector support
|   |-- tests/              # Pytest test suite
|   |-- Dockerfile
|   |-- requirements.txt
|
|-- docker-compose.yml      # Orchestration for DB, Redis, Backend, Celery, Frontend
|-- .env.example            # Environment configuration template
|-- .gitignore              # Git ignore rules
|-- README.md               # Documentation
```

---

## Local Development Quick Start

### Option A: Using Docker Compose (Recommended)

1. Clone repository and copy environment configuration:
   ```bash
   cp .env.example .env
   ```
2. Make the GitHub App private key available to the containers. A host path such as
   `C:\Users\you\keys\app.pem` does not exist inside Linux containers, so Compose mounts the
   file read-only at `/run/secrets/github-app.pem` and points `GITHUB_PRIVATE_KEY_PATH` there.
   Either copy the key to `./secrets/github-app.pem` (git-ignored), or set its host path in `.env`:
   ```bash
   GITHUB_PRIVATE_KEY_FILE=C:/Users/you/keys/app.pem
   ```
   (Compose overrides the database, Redis and Celery URLs to the container hostnames, so the
   `localhost` values in `.env` keep working for local, non-Docker development.)
3. Start all services (PostgreSQL + pgvector, Redis, FastAPI, Celery, React):
   ```bash
   docker compose up --build
   ```
4. Access services:
   - **Frontend Dashboard**: [http://localhost:5173](http://localhost:5173)
   - **FastAPI OpenAPI Docs**: [http://localhost:8000/api/v1/docs](http://localhost:8000/api/v1/docs)
   - **Liveness Health Check**: [http://localhost:8000/health](http://localhost:8000/health)
   - **Readiness Probe**: [http://localhost:8000/ready](http://localhost:8000/ready)

---

### Option B: Running Locally on Host

#### 1. Backend Setup
```bash
# Navigate to backend
cd backend

# Create & activate Python 3.12 virtual environment
python -m venv venv
# On Windows:
venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Run migrations
alembic upgrade head

# Run backend test suite
pytest tests -v

# Start FastAPI server
uvicorn app.main:app --reload --port 8000
```

#### 2. Celery Worker (in a separate terminal)
Indexing runs in the worker; the API only queues jobs. Redis must be running.
```bash
cd backend
venv\Scripts\activate
# Windows needs the solo pool (Celery's default prefork pool is not supported on Windows)
celery -A app.workers.celery_app worker --loglevel=info --pool=solo
```

#### 3. Frontend Setup (in a separate terminal)
```bash
cd frontend
npm install
npm run dev        # development server
npm test           # Vitest component tests
npm run build      # type-check + production build
```

#### Local end-to-end check (optional)
`backend/scripts/e2e_local.py` runs the real API, a real Celery worker, Redis and
PostgreSQL + pgvector, with GitHub and Gemini replaced by a local HTTP server serving
this project's own source. It wipes the disposable `codelens_test` database.
```bash
cd backend
venv\Scripts\python scripts\e2e_local.py
```

#### Live PostgreSQL tests (optional)
The default test suite uses SQLite. To also run migrations, type checks and pgvector
queries against real PostgreSQL, start the database (`docker compose up -d db`), create a
**disposable** database, and point the tests at it. These tests drop and recreate every
table in that database, so never use your development database.
```bash
docker exec codelens_db createdb -U postgres codelens_test
CODELENS_TEST_POSTGRES_URL=postgresql+psycopg://postgres:postgres@localhost:5432/codelens_test pytest tests -v
```
(In PowerShell: `$env:CODELENS_TEST_POSTGRES_URL="postgresql+psycopg://..."` then `pytest`.)

> **Database schema is managed only by Alembic.** The API no longer creates tables at
> startup; always run `alembic upgrade head` first (Docker Compose does this for you).
> If you have an older local SQLite file that was created automatically by a previous
> version (it has tables but no `alembic_version` table), either delete it and run
> `alembic upgrade head`, or mark it as current with `alembic stamp head`.

---

## GitHub App setup

CodeLens uses a single **GitHub App** for both sign-in and repository access. Repository
access is read-only.

1. Create a GitHub App (GitHub → Settings → Developer settings → GitHub Apps → New).
2. **Repository permissions** (read-only): *Contents: Read*, *Metadata: Read*,
   *Pull requests: Read*. Do not grant any write permission.
3. **Subscribe to events**: *Installation*, *Installation repositories*, *Push*, *Pull request*.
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
  downloaded, parsed or embedded again. Push webhooks to the default branch queue an
  incremental job pinned to the pushed commit.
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
| `app.workers.tasks.incremental_reindex(repository_id, commit_sha)` | Push webhook on the default branch |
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
* "Which functions call X?" is answered from code text (keyword and symbol matches).
  There is no call graph yet (Phase 6), so callers whose code is not retrieved can be
  missed.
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
* Importers and context come from the last indexed commit, which may differ from the PR's
  merge base (the report says so). There is no call graph yet (Phase 6).
* PRs with more than 300 changed files use GitHub's PR-files listing (max 3000 files).
  GitHub omits patches for very large diffs; those files are listed as skipped.
* Diff hunks and retrieved code (after secret redaction) are sent to the Gemini API.
* Progress uses polling every 3 seconds (no websockets).
* An installation belongs to the first CodeLens user who links it (see GitHub App setup).

---

## Current Status

**Phases 1–5 are implemented**:
* foundation;
* GitHub App integration: sign-in, installations, read-only repository access, webhooks;
* repository indexing: discovery, secret screening, Tree-sitter parsing, syntax-aware
  chunking, Gemini embeddings, PostgreSQL/pgvector persistence, Celery pipeline, indexing UI;
* repository-aware RAG: hybrid retrieval, token-budgeted context, grounded Gemini answers
  with validated citations, persisted conversations, chat UI with a citation viewer;
* pull request analysis: hardened webhooks, commit-pinned diff analysis, deterministic
  rules, validated LangGraph/Gemini reviewers, risk scoring, PR list, report and review
  history pages.

**Planned (not implemented):**
* Phase 6: dependency graph and impact analysis.
* The Impact Analysis page is a placeholder until then.
