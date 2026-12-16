# Dependency graph and change impact

The static import, call and inheritance graph, and the change-impact analysis built on it.

## How it works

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
