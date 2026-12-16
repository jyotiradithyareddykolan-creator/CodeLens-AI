# Codebase chat

Repository-aware retrieval and grounded answers with validated file and line citations.

## How it works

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
