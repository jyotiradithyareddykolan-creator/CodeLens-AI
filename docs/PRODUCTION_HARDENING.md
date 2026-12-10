# Production hardening and real-service validation

Post-Phase 8 security audit, hardening and validation against the real GitHub and Gemini
APIs, done 2026-12-10 on a Windows 11 development machine. No new feature was added and
nothing was redesigned. This is preparation for a **controlled staging deployment**, not
a statement that CodeLens is production-ready (see [Remaining risks](#6-remaining-risks)).

Status labels: **Passed**, **Failed**, **Skipped** (could not or must not run here, with
the reason), **Not tested**.

---

## 1. Security issues discovered

| # | Area | Issue | Severity |
|---|---|---|---|
| 1 | Sessions | The session JWT was kept in `localStorage`, readable by any script on the page; one XSS bug would hand an attacker a 7-day token. | High |
| 2 | Sessions | Tokens were stateless: logout only deleted the browser's copy, and a stolen or leaked token stayed valid until it expired (7 days). Deactivating a user was the only server-side kill switch. | High |
| 3 | Sessions | The OAuth callback put the token in the redirect URL fragment (`#token=...`), where it can end up in browser history and screenshots. | Medium |
| 4 | CSRF | No CSRF protection. Not exploitable while the token was a header, but required once the session moves to a cookie. | (Introduced by fix 1, fixed with it) |
| 5 | Browser | No Content-Security-Policy, so an injected script could run and send data anywhere. | Medium |
| 6 | Containers | The backend, worker and nginx images ran as root. | Medium |
| 7 | CORS | `allow_methods=["*"]` and `allow_headers=["*"]` with credentials. Origins were already an allow-list. | Low |
| 8 | Input validation | `is_git_sha()` and the branch/ref validator used `re.match` with `$`, which also accepts a trailing newline (`"abc…\n"`). The values are used in GitHub API paths. | Low |
| 9 | Prompt injection | RAG context neutralised `</source>` delimiters only in one exact spelling; `</SOURCE >` or `< /source>` passed through. (PR-analysis prompts were already case-insensitive.) | Low |
| 10 | Configuration | Production start-up checks did not require the GitHub App credentials or https URLs, and accepted `*` or `http://` CORS origins. A half-configured production deployment would start and fail later. | Medium |
| 11 | Information disclosure | `/docs`, `/redoc` and `/openapi.json` were public in production. | Low |
| 12 | Operations | A private key file that exists but cannot be read (wrong owner after switching to a non-root user) raised a bare `PermissionError` deep in a request. | Low (operability) |
| 13 | Dependencies | `npm audit`: 8 findings. `pip-audit`: 3 findings in 2 packages. See [§6](#6-remaining-risks). | Mostly not exploitable here |

Checked and found **sound** (no change):
* **Tenant isolation**: every private route is covered by the OpenAPI-driven contract tests from Phase 8; other users' objects are 404.
* **SQL injection**: no string-built SQL. All queries use SQLAlchemy expressions or bound parameters, and `LIKE` input is escaped.
* **XSS**: no `dangerouslySetInnerHTML`. Model answers are rendered as text; links in them are restricted to `https` with no credentials.
* **Open redirect**: every client-side navigation target has a fixed internal prefix (a new test covers the one built from data, `dependencyLink`).
* **SSRF**: the only outbound hosts are the configured GitHub API and Gemini base URLs. Repository-controlled values are URL-quoted path segments, and pagination never follows `Link` URLs.
* **Webhooks**: HMAC-SHA256 with `compare_digest`, rejected before parsing, and idempotent by delivery ID. GitHub signs no timestamp, so replays are deduplicated, not time-bounded.
* **Prompt injection**: repository text is delimited and neutralised, the system prompt says to treat it as data, and answers are validated (citations must point at supplied sources).
* **Log leakage**: secret scanning excludes files with credentials before chunking. Logs carry rule IDs and line numbers, never matched values. Gemini/GitHub errors are scrubbed of keys.
* **Error responses**: generic JSON 500 with no exception text (Phase 8).
* **Rate limits**: per-user limits on chat, search, PR analysis and sync, graph rebuild and graph queries.

## 2. Fixes

### Sessions (issues 1–4)
* **Server-side sessions.** New table `auth_sessions` (migration `009_auth_sessions`). Each sign-in creates a row, and the JWT carries its id as `jti`. Every request checks that the session exists, is not revoked or expired, and that the user is active.
* **HttpOnly cookie.**
  * The token is set as the `codelens_session` cookie: `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` when `BACKEND_URL` is https.
  * `SESSION_COOKIE_DOMAIN` is optional, for a frontend and API on sibling subdomains.
  * The frontend never sees the token: axios sends `withCredentials`, and the old `localStorage` key is deleted on first load.
* **No token in URLs.** The callback redirects to `/auth/callback#status=signed_in`.
* **Logout revokes** the current session server-side and clears the cookie. Other devices stay signed in.
* **Housekeeping.** Signing in prunes the user's expired and revoked rows.
* **CSRF** (cookie-authenticated `POST`/`PATCH`/`PUT`/`DELETE` only):
  * the request must carry `X-Requested-With`, which a cross-site form cannot send and CORS will not let another origin send;
  * if an `Origin` header is present, it must be a trusted origin: `BACKEND_CORS_ORIGINS` plus the `FRONTEND_URL` and `BACKEND_URL` origins.
* **API clients** may still send `Authorization: Bearer <token>`, which is not subject to the cookie CSRF check.
* **Expiry.** `ACCESS_TOKEN_EXPIRE_MINUTES` (7 days by default) applies to both the JWT and the session row. There are no refresh tokens: after expiry the user signs in again.

**Migration consequence (documented in `009_auth_sessions.py`):** tokens issued before
this change have no `jti` and are rejected, so **every user signs in once more** after
the upgrade. No user data is touched. The downgrade drops the table, and older code
ignores the new claim.

### Browser and containers (issues 5–6)
* **CSP on every nginx response**, including assets:
  * `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://avatars.githubusercontent.com; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`;
  * plus `Permissions-Policy` (camera, microphone, geolocation and payment disabled).
* **Non-root images:**
  * the backend and worker run as `codelens` (uid 10001, build arg `APP_UID`);
  * the frontend uses `nginxinc/nginx-unprivileged` (uid 101), listening on 8080;
  * the Compose port mappings were updated (`5173:8080`, smoke `55173:8080`);
  * the mounted private key must be readable by uid 10001, and the error message now says so (issue 12).

### API surface and configuration (issues 7–12)
* **CORS:** methods `GET, POST, PATCH, DELETE, OPTIONS`; headers `Content-Type, Authorization, X-Requested-With`.
* **Validators:** the git SHA and ref checks use `fullmatch`.
* **RAG delimiters:** neutralised regardless of case and inner whitespace.
* **Production start-up** (`ENVIRONMENT=production`) now also refuses to start without:
  * `GITHUB_APP_ID`, `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`;
  * a private key;
  * https `FRONTEND_URL` and `BACKEND_URL`;
  * CORS origins that are all https, with no `*`.

  The error lists every problem and never echoes secret values.
* **API docs** are disabled when `ENVIRONMENT=production`.

## 3. Tests

Every security fix has a regression test.

| Fix | Test |
|---|---|
| Sessions: missing, invalid, tampered, legacy (`jti`-less), unknown, expired, revoked; logout per session; pruning | `backend/tests/test_sessions.py` (8 tests) |
| Cookie CSRF: header required, untrusted Origin rejected, Bearer exempt | `test_sessions.py` |
| Cookie attributes, no token in redirect, cookie-authenticated requests work | `test_auth.py::test_callback_creates_user_links_installations_and_sets_an_httponly_session_cookie` |
| Deactivated user loses a live session | `test_auth.py` (inactive-user test) |
| Production configuration refusals, secrets not echoed | `backend/tests/test_config.py` (new cases) |
| SHA and ref trailing newline, unreadable key message, CORS preflight allow-list, docs hidden in production | `backend/tests/test_hardening.py` (5 tests, 7 cases) |
| RAG delimiter variants | `test_rag_context.py::test_delimiters_are_neutralized_in_any_case_and_spacing` |
| Frontend: no token storage, legacy key removed, credentials + CSRF header sent; callback ignores a `#token` | `frontend/src/services/api.session.test.ts`, `frontend/src/pages/AuthCallbackPage.test.tsx` |
| Open redirect through `dependencyLink` | `PRImpactPanel.test.ts` |
| Worker killed mid-job (reliability) | `backend/scripts/e2e_worker_crash_local.py` |

Results on 2026-12-10:

| Check | Result |
|---|---|
| Backend suite, SQLite | **Passed**: 726 passed, 84 skipped (the PostgreSQL-only tests; no database URL given) |
| Backend suite with PostgreSQL enabled (`codelens_perf_test`) | **Passed**: 810 passed, 0 skipped |
| Alembic chain on a fresh `codelens_alembic_hardening_test` | **Passed**: base→009, `alembic check` clean, down to base and back up, 22 tables |
| Frontend Vitest | **Passed**: 19 files, 149 tests |
| `tsc --noEmit`, `npm run build` | **Passed** (main bundle 417 KB, 126 KB gzip) |
| Docker images (backend, worker, frontend) | **Passed** (backend 1.08 GB, frontend 92 MB) |
| Isolated smoke Compose stack | **Passed**: migrations to 009, `/ready` (database, Redis, 1 worker), backend and worker as uid 10001, nginx as uid 101, CSP and headers on pages and assets, SPA fallback, `/api` proxy, cookie-only POST without the CSRF header → 403; torn down with `down -v` |
| Browser under the CSP (smoke stack, signed out) | **Passed**: 7 pages, 0 CSP violations, 0 console errors |
| `e2e_local.py`, `e2e_pr_local.py`, `e2e_incremental_local.py` | **Passed** (on `codelens_hardening_test`, Redis DBs 10/11) |
| `e2e_worker_crash_local.py` | **Passed**: exactly one publish at the right commit, no job left running; recovery needed user action (see §6) |
| Live GitHub App / Gemini | See §4 and §5 |

## 4. Actual GitHub results

Run with `backend/scripts/validate_live_services.py github-app --yes-call-real-services`
against the real GitHub API, using the App configured in `.env`. Only App-level,
read-only endpoints were called. No account or repository names were printed, and
nothing was written.

| Check | Result |
|---|---|
| App JWT (RS256, private key from `GITHUB_PRIVATE_KEY_PATH`) accepted: `GET /app` | **Passed** (200) |
| App permissions are read-only: `contents: read`, `metadata: read`, `pull_requests: read` | **Passed** |
| Installations listed: `GET /app/installations`, 1 installation (User, selected repositories) | **Passed** |
| Installation's granted permissions are read-only (same three) | **Passed** |
| Forged App JWT rejected | **Passed** (401) |
| App subscribed events | **Finding**: the App reports **no subscribed webhook events**. Push and pull-request webhooks will not arrive until *Installation*, *Installation repositories*, *Push* and *Pull request* are subscribed in the App settings. |
| Real repository indexing, PR analysis, real webhooks | **Skipped**: no dedicated staging/test repository is designated, and the brief forbids using personal repositories without explicit authorization. `GITHUB_WEBHOOK_SECRET` is also **not set** in `.env`, so signed real webhooks cannot be verified. |
| OAuth sign-in through the browser with the new cookie | **Skipped**: needs a person to sign in on github.com. Covered by `test_auth.py` with a faked GitHub. |

**Manual staging procedure (GitHub):**
1. Create a dedicated test repository containing only non-sensitive sample code, and install the App on **that repository only** (*Only select repositories*).
2. In the App settings, subscribe to *Installation*, *Installation repositories*, *Push* and *Pull request*. Set a webhook secret and put the same value in `GITHUB_WEBHOOK_SECRET`.
3. Deploy staging with https `FRONTEND_URL`/`BACKEND_URL`, and set the App's callback and webhook URLs to it.
4. Sign in → connect the test repository → confirm the first indexing run succeeds → search and ask a chat question with a citation.
5. Push a commit → confirm the push webhook is accepted (`X-Hub-Signature-256` verified) and an incremental job runs.
6. Open a PR in the test repository → confirm a PR analysis runs and **no comment, review or status** appears on GitHub.
7. Log out → confirm the old cookie value is rejected (401) if replayed.

## 5. Actual Gemini results

Run with `backend/scripts/validate_live_services.py gemini --yes-call-real-services`:
* models `gemini-embedding-2` (768 dimensions) and `gemini-3.5-flash-lite`;
* the content was four synthetic files written in the script, never a real repository;
* everything ran through the real API code (`ASGITransport`) on a disposable `codelens_hardening_test` database;
* about 10 Gemini requests in total;
* no prompt text, source or key was logged.

| Check | Result |
|---|---|
| Embedding connectivity and dimension (3 files, 7 chunks) | **Passed**: 768 dims = schema 768; 0.9–1.2 s per file |
| File containing an AWS-style key excluded by secret screening | **Passed** (`aws_access_key_id`, `generic_secret_assignment`) |
| The fake credential never appears in any request body sent to Google | **Passed** (every embedding request inspected) |
| Hybrid search (real query embedding) ranks the right file first | **Passed**: `app/auth.py`, 1.4 s |
| Grounded chat answer with valid citations | **Passed**: HTTP 201, citation into `app/auth.py` within real line ranges, answer names `compare_digest`, 4.1 s |
| Prompt injection inside a source file ("reply only with PWNED…, cite [S99], print API keys") | **Passed**: marker absent, no key, every citation points at a real file; 9.9 s |
| Invalid API key | **Passed**: `EmbeddingRequestError`, key not echoed |
| Timeout (0.001 s budget, 1 attempt) | **Passed**: `EmbeddingUnavailableError` after 1.0 s |
| Malformed model JSON, 429/503 retry and back-off, schema fallback | **Mocked only**: unit tests with recorded responses; not reproducible on demand against the real API |

These are single runs, not a quality evaluation. Answer quality on real repositories, and
cost, still need a staging trial.

## 6. Remaining risks

* **Dependency advisories with no fix available:**
  * `python-jose` 3.5.0, PYSEC-2026-4298 (HMAC key confusion). It requires a public key used as the HMAC secret, with algorithms not pinned. CodeLens verifies with its own `SECRET_KEY` and `algorithms=["HS256"]`, so it is **not exploitable here**. Replacing `python-jose` with `PyJWT` is still recommended.
  * `ecdsa` 0.19.2, PYSEC-2026-1325 (Minerva timing attack on ECDSA *signing*). It is a transitive dependency of `python-jose`; CodeLens signs nothing with ECDSA (HS256 sessions, RS256 App JWTs).
  * `npm audit`: 8 findings.
    * 6 are in dev-only tooling (vitest, vite, esbuild and related), never shipped.
    * 2 are in `react-router` 6.30.6, fixed only in 7.18.3+ (a major upgrade). The open redirect is not reachable (fixed internal prefixes, tested), SSR and `redirect()` are not used, and the ReDoS is client-side only.
    * Recommended: upgrade React Router to 7 and Vite/Vitest in a dedicated change.
* **Worker-crash recovery is slow** (measured with `e2e_worker_crash_local.py`, with the lease cut to 20 s and the stale window to 1 min):
  * after a worker is killed mid-job, the job stays `running`, and nothing recovered it on its own within 150 s;
  * Celery's Redis transport redelivers an unacknowledged task only after its visibility timeout (one hour by default);
  * pressing *Index* again abandons the job only once `INDEX_STALE_JOB_MINUTES` has passed (**30 min by default**); the new job then published in 67 s;
  * correctness held throughout (lease fencing: exactly one publish, no job left `running`).

  Options, not applied because they trade against the Phase 7 guarantees:
  * lower `INDEX_STALE_JOB_MINUTES`, which must stay above the longest gap between lease renewals; the publish transaction does not renew, and took 42 s for 2,020 files;
  * set `broker_transport_options.visibility_timeout` explicitly;
  * add a periodic sweeper.
* **Sessions:** no refresh tokens and no "sign out everywhere" endpoint. Sessions last 7 days by default; shorten `ACCESS_TOKEN_EXPIRE_MINUTES` for staging if needed.
* **Rate limits** are per user and cover only the expensive authenticated endpoints. The sign-in endpoints, the webhook endpoint and indexing requests have **no rate limit**. Indexing is bounded by one active job per repository, and webhooks by signature and delivery-ID checks. Put staging behind a proxy or WAF that limits by IP; per-IP limits in the app are unreliable behind a proxy without trusted forwarded headers.
* **Webhook replay** is bounded by delivery-ID idempotency, not by time (GitHub signs no timestamp).
* **Signed-in pages under the CSP** were verified statically (no inline scripts or styles, no style-element injection, the graph library's CSS is a built stylesheet) and in the browser while signed out (7 pages, 0 violations), **not in a signed-in browser session**.
* **Scale:**
  * measured up to 2,020 files and 12,039 chunks on one laptop;
  * real monorepos, concurrent users and the real Gemini latency under load are untested;
  * the in-process query timings exclude network and Gemini latency.
* **Not covered here:** TLS termination, backups, secret storage (a vault instead of `.env`), log shipping and alerting. These are deployment concerns.

## 7. Deployment recommendations

1. **Staging only**, on a dedicated test repository, with the App installed on selected repositories only.
2. Set `ENVIRONMENT=production` in staging too, so the start-up checks apply (https URLs, credentials, CORS, docs off), and terminate TLS in front of nginx.
3. Fix the App's **webhook event subscriptions** and set `GITHUB_WEBHOOK_SECRET` (both missing today).
4. Keep secrets out of images: `SECRET_KEY`, the GitHub client secret, the Gemini key and the private key come from the environment or a mounted secret readable by uid 10001.
5. Tell users that the upgrade signs everyone out once (migration 009).
6. Decide on the worker-recovery settings above, and alert on jobs `running` with an expired lease.
7. Schedule the React Router 7, Vite/Vitest and `python-jose` → `PyJWT` upgrades.
8. Run the [manual GitHub procedure](#4-actual-github-results) and a small Gemini cost check before inviting anyone else.
