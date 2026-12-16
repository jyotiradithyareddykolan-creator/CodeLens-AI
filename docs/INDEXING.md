# Repository indexing

How CodeLens discovers, parses, chunks and embeds a repository, and how later pushes are re-indexed incrementally.

## Initial indexing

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

## Incremental indexing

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
