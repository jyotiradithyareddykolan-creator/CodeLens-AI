# Pull request analyzer

Commit-pinned analysis of pull request diffs: deterministic rules, validated AI reviewers, risk score and graph impact.

## How it works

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
