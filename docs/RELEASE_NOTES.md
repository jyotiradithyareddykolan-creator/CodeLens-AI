# Release notes

What the integration and hardening passes changed after the main features were built.

## Platform integration and release readiness

Phase 8 added no new product feature. It checked that the seven phases work as one
product, fixed the gaps found, and recorded what was verified (see
[`docs/RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md)).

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

## Production hardening

A security audit and hardening pass followed Phase 8. The details are in
[`docs/PRODUCTION_HARDENING.md`](PRODUCTION_HARDENING.md).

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
