# CodeLens AI — Release checklist (Phase 8, 2026-12-10)

Evidence was collected on one Windows 11 development machine with Docker 29.7.2,
Python 3.12.0 and Node 24. The PostgreSQL databases used were disposable: `codelens_test`,
`codelens_alembic_test` (created and then dropped) and `codelens_compose_test` (inside a
throw-away container). `codelens_ai` and `codelens_validate` were not touched.

> **External services:** real GitHub and real Google Gemini were **not** called during
> Phase 8. Every test and end-to-end script uses fakes: an in-process fake or a local HTTP
> server implementing the GitHub REST and Gemini endpoints CodeLens calls. Passing those
> checks shows CodeLens handles the documented API shapes correctly, not that the real
> services, credentials, quotas or GitHub App configuration work.

## Verified

| Area | Evidence |
|---|---|
| Backend suite, SQLite | `pytest tests`: 700 passed, 84 skipped (the PostgreSQL-only tests), 212 s |
| Backend suite, PostgreSQL 16 + pgvector | `CODELENS_TEST_POSTGRES_URL=…/codelens_test pytest tests`: 784 passed, 0 skipped, 278 s |
| Cross-feature workflow | `test_platform_workflow.py`, on both databases. Covers: index → search → chat citation → graph callers → PR impact (callers and tests) → file deleted at the next commit → incremental reindex. The graph, search and source follow the new commit; the PR report and chat citation stay frozen; disconnecting during an analysis leaves no rows |
| Authentication on every route | `test_api_contracts.py`: every non-public route answers 401 with no token, a malformed token, or a token for an unknown user |
| Tenant isolation on every route | `test_api_contracts.py`: another user gets 404 on all 40+ resource routes, and nothing is modified |
| Error format | JSON `detail` for 401/404/422/500. The 500 response carries no exception text, SQL or credentials and keeps CORS headers |
| Indexing concurrency | Lease, fencing and supersession tests in the suites, plus `e2e_incremental_local.py` with two real Celery workers (passed) |
| Webhook signature and idempotency | Existing webhook tests (`test_webhooks.py`, `test_pr_webhooks.py`) pass on both databases |
| Real-stack end-to-end with a real API, Celery worker, Redis and PostgreSQL; GitHub and Gemini faked | `e2e_local.py` passed (82 s); `e2e_pr_local.py` passed (38 s); `e2e_incremental_local.py` passed (158 s). Run on Redis DBs 14/15 |
| Alembic chain | On a clean `codelens_alembic_test`: base→head 1.8 s, `alembic check` clean, head→base 0.7 s, re-upgrade and check clean; head `008_incremental_indexing`, 21 tables, pgvector 0.8.7 |
| Frontend tests | Vitest: 17 files, 142 tests passed |
| TypeScript | `tsc --noEmit` clean |
| Production build | `npm run build` succeeded (7.1 s and 8.2 s on two runs); main bundle 407 KB (122 KB gzip) |
| Docker images | `docker build` for backend (1.08 GB) and frontend (103 MB) succeeded |
| Compose startup | Isolated `docker-compose.smoke.yml` stack: migrations 001→008 applied; `/health` 200; `/ready?details=true` reports the database, Redis and 1 worker; nginx serves the SPA, proxies `/api` and sends the security headers; torn down with `down -v` |
| Configuration | `.env.example` parses into `Settings`; every operator-relevant setting is documented; production refuses insecure `SECRET_KEY`, `DEBUG` and a missing webhook secret (`test_config.py`) |
| Secrets in the repository | `.env`, `*.pem` and `secrets/` are git-ignored; no secret is in the Phase 8 diff |

## Partially verified

| Area | What is and is not covered |
|---|---|
| Performance | Measured, in-process, on one machine with synthetic repositories (220 files / 1,239 chunks) and the 128-file Phase 7 fixture. Gemini and GitHub latency are excluded. Large monorepos were not measured |
| Frontend usability and accessibility | Loading, error, empty, stale and signed-out states have component tests. Icon-only buttons were checked for accessible names. No screen-reader or full keyboard audit was done, and no cross-browser testing |
| Docker build reliability | The backend build depends on PyPI. The first attempt failed with pip read timeouts ("No matching distribution found for xxhash>=3.5.0"); the retry succeeded after 29 minutes and 12 network retries. That was the network, not the code, but builds on slow networks may need retries or a package mirror |
| Container hardening | Security headers were added. **Post-Phase 8:** the containers run as non-root users, and a CSP is set (verified in the smoke stack); see `PRODUCTION_HARDENING.md` |

## Not verified

* Deployment to any hosted environment: TLS termination, a public webhook URL, production
  secrets management, backups.
* Behaviour under multi-user load or with several API replicas.
* Upgrading a long-lived production database through migrations 001→008 with real data.
  Only clean databases and the test fixtures were migrated.
* Browsers other than the jsdom test environment and the developer's own browser.

## Blocked by external services

| Area | Why |
|---|---|
| Real GitHub App: sign-in, installation listing, repository fetch, webhooks from github.com | Not used in Phase 8. **Post-Phase 8:** App authentication and read-only permissions verified for real. Repositories, PRs and webhooks still need a designated test repository, the webhook secret and event subscriptions |
| Real Gemini: embeddings, chat generation, AI PR review | Not used in Phase 8. **Post-Phase 8:** embeddings, hybrid search, grounded chat, a prompt-injection probe, an invalid key and a timeout verified on synthetic code. AI PR review against the real model and answer quality on real repositories remain unverified |

## Before a production release

1. Run the real GitHub App and Gemini checks manually against a staging deployment.
2. Set `ENVIRONMENT=production`, a strong `SECRET_KEY`, `GITHUB_WEBHOOK_SECRET`, and
   exact `BACKEND_CORS_ORIGINS`.
3. Put TLS in front of nginx and the API. (CSP and non-root containers were added
   post-Phase 8.)
4. Back up the production database before `alembic upgrade head`.

---

The post-Phase 8 hardening pass (sessions, CSRF, CSP, non-root containers, production
configuration, real-service validation) is recorded in
[`PRODUCTION_HARDENING.md`](PRODUCTION_HARDENING.md).
