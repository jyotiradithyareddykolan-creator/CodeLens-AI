from typing import List, Optional
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

INSECURE_DEFAULT_SECRET_KEY = "default-insecure-development-secret-key-32-chars-minimum"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # Validation errors must never echo configuration values (they include secrets).
        hide_input_in_errors=True,
    )

    # Project metadata
    PROJECT_NAME: str = "CodeLens AI"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    # SQL statement logging is opt-in: bound parameters can contain sensitive data.
    DATABASE_ECHO: bool = False

    # Public URLs used to build OAuth redirects
    FRONTEND_URL: str = "http://localhost:5173"
    BACKEND_URL: str = "http://localhost:8000"

    # Security
    SECRET_KEY: str = INSECURE_DEFAULT_SECRET_KEY
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days
    OAUTH_STATE_EXPIRE_SECONDS: int = 600
    # Browser session cookie (HttpOnly, SameSite=Lax; Secure when BACKEND_URL is https).
    # Leave the domain empty (host-only) unless the frontend is served from a sibling
    # subdomain of the API, e.g. ".example.com".
    SESSION_COOKIE_DOMAIN: Optional[str] = None

    # CORS
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
    ]

    # Database
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "codelens_ai"
    
    DATABASE_URL: Optional[str] = None
    ASYNC_DATABASE_URL: Optional[str] = None

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: Optional[str], info) -> str:
        if isinstance(v, str) and v:
            return v
        values = info.data
        user = values.get("POSTGRES_USER", "postgres")
        pwd = values.get("POSTGRES_PASSWORD", "postgres")
        host = values.get("POSTGRES_HOST", "localhost")
        port = values.get("POSTGRES_PORT", 5432)
        db = values.get("POSTGRES_DB", "codelens_ai")
        return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"

    @field_validator("ASYNC_DATABASE_URL", mode="before")
    @classmethod
    def assemble_async_db_connection(cls, v: Optional[str], info) -> str:
        if isinstance(v, str) and v:
            return v
        values = info.data
        user = values.get("POSTGRES_USER", "postgres")
        pwd = values.get("POSTGRES_PASSWORD", "postgres")
        host = values.get("POSTGRES_HOST", "localhost")
        port = values.get("POSTGRES_PORT", 5432)
        db = values.get("POSTGRES_DB", "codelens_ai")
        return f"postgresql+asyncpg://{user}:{pwd}@{host}:{port}/{db}"

    # Redis & Celery
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    # AI & Embeddings (Gemini)
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_API_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    # Verified against Google's model and deprecation pages (Nov 2026):
    # gemini-embedding-2 is current; gemini-embedding-001 remains available until
    # 2028-05-14; text-embedding-004 was shut down on 2026-01-14.
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-2"
    # Recommended values: 768, 1536, 3072 (supported 128-3072). pgvector HNSW indexes
    # support up to 2000 dimensions. Changing this requires re-indexing.
    GEMINI_EMBEDDING_DIMENSIONS: int = 768
    # Texts per batchEmbedContents call.
    GEMINI_EMBEDDING_BATCH_SIZE: int = 100
    GEMINI_TIMEOUT_SECONDS: float = 60.0
    GEMINI_MAX_RETRIES: int = 5
    GEMINI_MAX_RETRY_WAIT_SECONDS: float = 120.0
    # Generation model for AI Codebase Chat (Phase 4). Verified against Google's models
    # page (Nov 2026): gemini-3.5-flash-lite is the stable fast/low-cost model
    # recommended for new projects; gemini-2.5-flash is deprecated (auto-routed from
    # 2026-12-01). An empty value falls back to this default.
    GEMINI_LLM_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_GENERATION_TIMEOUT_SECONDS: float = 60.0
    # Interactive requests: few, short retries (rate limits / 5xx) before failing.
    GEMINI_GENERATION_MAX_RETRIES: int = 2
    GEMINI_GENERATION_MAX_RETRY_WAIT_SECONDS: float = 10.0
    GEMINI_GENERATION_MAX_OUTPUT_TOKENS: int = 4096
    # Ignored by Gemini 3.6 Flash and newer; honoured by older models.
    GEMINI_GENERATION_TEMPERATURE: float = 0.2

    # Repository-aware RAG (Phase 4)
    RAG_VECTOR_CANDIDATES: int = 30  # nearest chunks fetched from pgvector
    RAG_KEYWORD_CANDIDATES: int = 30  # full-text matches fetched from PostgreSQL
    RAG_SYMBOL_CANDIDATES: int = 20  # exact symbol-name / file-path matches
    RAG_TOP_K: int = 12  # chunks kept after fusion (before the token budget)
    RAG_RRF_K: int = 60  # Reciprocal Rank Fusion constant
    # Vector hits below this cosine similarity are discarded. Calibrated on a real index
    # with gemini-embedding-2 (768 dims, Nov 2026): relevant code scored 0.64-0.74 and an
    # unrelated question topped out at 0.60. Re-calibrate when changing the model.
    RAG_MIN_VECTOR_SIMILARITY: float = 0.62
    # Keyword hits scoring below this fraction of the best keyword score are discarded.
    RAG_KEYWORD_RELATIVE_THRESHOLD: float = 0.15
    # Estimated-token budget for retrieved code in the prompt (never exceeded).
    RAG_CONTEXT_TOKEN_BUDGET: int = 6000
    # Earlier conversation turns sent with a question.
    RAG_HISTORY_MAX_MESSAGES: int = 6
    RAG_HISTORY_TOKEN_BUDGET: int = 1500
    RAG_MAX_QUESTION_CHARS: int = 2000
    # Questions per user per minute (AI chat calls Gemini twice per question).
    CHAT_RATE_LIMIT_PER_MINUTE: int = 10
    # Gemini-backed code searches (vector / hybrid) per user per minute. Keyword search
    # never calls Gemini and is not limited.
    SEARCH_RATE_LIMIT_PER_MINUTE: int = 10

    # Pull Request Analyzer (Phase 5)
    # Analyse PRs automatically on opened / synchronize / reopened / ready_for_review webhooks.
    PR_ANALYSIS_AUTO: bool = True
    PR_ANALYSIS_ANALYZE_DRAFTS: bool = False  # draft PRs are analysed only on request
    # Celery queue for analysis tasks. "celery" is the default queue every worker
    # consumes; use a dedicated name (e.g. "pr_analysis") with a worker started with -Q.
    PR_ANALYSIS_QUEUE: str = "celery"
    PR_ANALYSIS_MAX_ATTEMPTS: int = 4  # transient GitHub failures are retried
    PR_ANALYSIS_STALE_MINUTES: int = 20  # running analysis without heartbeat is recovered
    # Delay before analysing a pushed commit, so quick successive pushes collapse.
    PR_ANALYSIS_SYNC_DELAY_SECONDS: int = 30
    PR_ANALYSIS_RATE_LIMIT_PER_MINUTE: int = 5  # manual analysis requests per user
    PR_ANALYSIS_REPO_HOURLY_LIMIT: int = 30  # analyses started per repository per hour
    PR_SYNC_RATE_LIMIT_PER_MINUTE: int = 6  # "Sync PRs" requests per user
    PR_ANALYSIS_MAX_FILES: int = 300  # changed files analysed per PR
    PR_ANALYSIS_MAX_PATCH_LINES: int = 3000  # diff lines analysed per file
    PR_ANALYSIS_MAX_FINDINGS: int = 50
    PR_ANALYSIS_MAX_FINDINGS_PER_FILE: int = 10
    # AI reviewers (Gemini). Without GEMINI_API_KEY the analysis is deterministic only.
    PR_ANALYSIS_LLM_ENABLED: bool = True
    PR_ANALYSIS_DIFF_TOKEN_BUDGET: int = 12000  # changed code sent to each reviewer
    PR_ANALYSIS_CONTEXT_TOKEN_BUDGET: int = 3000  # repository context per reviewer
    # Dependency graph (Phase 6). The graph is built while indexing; rebuild = full re-index job.
    GRAPH_REBUILD_RATE_LIMIT_PER_MINUTE: int = 2  # manual graph rebuilds per user
    GRAPH_QUERY_RATE_LIMIT_PER_MINUTE: int = 120  # graph explorer / impact requests per user

    @field_validator("GEMINI_LLM_MODEL", mode="before")
    @classmethod
    def default_llm_model(cls, v):
        v = (v or "").strip()
        v = v[len("models/"):] if v.startswith("models/") else v
        return v or "gemini-3.5-flash-lite"

    @field_validator("RAG_CONTEXT_TOKEN_BUDGET")
    @classmethod
    def context_budget_in_range(cls, v: int) -> int:
        if not 1000 <= v <= 200_000:
            raise ValueError("RAG_CONTEXT_TOKEN_BUDGET must be between 1000 and 200000")
        return v

    @field_validator("RAG_TOP_K", "RAG_VECTOR_CANDIDATES", "RAG_KEYWORD_CANDIDATES", "RAG_SYMBOL_CANDIDATES")
    @classmethod
    def retrieval_limits_in_range(cls, v: int) -> int:
        if not 1 <= v <= 100:
            raise ValueError("RAG retrieval limits must be between 1 and 100")
        return v

    @field_validator("GEMINI_EMBEDDING_MODEL")
    @classmethod
    def strip_model_prefix(cls, v: str) -> str:
        v = v.strip()
        return v[len("models/"):] if v.startswith("models/") else v

    @field_validator("GEMINI_EMBEDDING_DIMENSIONS")
    @classmethod
    def embedding_dimensions_in_range(cls, v: int) -> int:
        if not 128 <= v <= 3072:
            raise ValueError("GEMINI_EMBEDDING_DIMENSIONS must be between 128 and 3072")
        return v

    @field_validator("GEMINI_EMBEDDING_BATCH_SIZE")
    @classmethod
    def batch_size_in_range(cls, v: int) -> int:
        if not 1 <= v <= 250:
            raise ValueError("GEMINI_EMBEDDING_BATCH_SIZE must be between 1 and 250")
        return v

    # GitHub App Integration
    GITHUB_APP_ID: Optional[str] = None
    # Public slug of the GitHub App (github.com/apps/<slug>), used for the install link
    GITHUB_APP_SLUG: Optional[str] = None
    GITHUB_CLIENT_ID: Optional[str] = None
    GITHUB_CLIENT_SECRET: Optional[str] = None
    GITHUB_WEBHOOK_SECRET: Optional[str] = None
    GITHUB_PRIVATE_KEY_PATH: Optional[str] = None
    GITHUB_PRIVATE_KEY: Optional[str] = None

    # GitHub API client behaviour
    GITHUB_API_URL: str = "https://api.github.com"
    GITHUB_TIMEOUT_SECONDS: float = 30.0
    GITHUB_MAX_RETRIES: int = 4
    # Longest single wait for a rate-limit reset / Retry-After before giving up.
    GITHUB_MAX_RETRY_WAIT_SECONDS: float = 120.0

    # Repository discovery limits (protect workers from pathological repositories)
    INDEX_MAX_CANDIDATE_FILES: int = 50_000
    INDEX_MAX_TREE_REQUESTS: int = 2_000
    # Indexing jobs
    INDEX_MAX_ATTEMPTS: int = 5  # automatic retries for rate limits / transient failures
    INDEX_STALE_JOB_MINUTES: int = 30  # active job without progress for this long is abandoned
    INDEX_FETCH_CONCURRENCY: int = 8  # parallel blob downloads per job
    # Worker lease on a running job; renewed with every progress update. An expired lease
    # lets a redelivered task take the job over, and fences the old worker out.
    INDEX_LEASE_SECONDS: int = 600

    # Processing Limits
    MAX_FILE_SIZE_BYTES: int = 1024 * 1024  # 1 MB
    # Upper bound (estimated tokens) for a chunk's content plus its context header.
    # Must stay well below the embedding model's per-text input limit (2,048 for
    # gemini-embedding-001).
    CHUNK_MAX_TOKENS: int = 500
    # Not used by the syntax-aware chunker: split parts carry their enclosing
    # signatures as structured context instead of duplicated source text.
    CHUNK_OVERLAP_TOKENS: int = 50
    # Calibration factor for app.indexing.tokens.estimate_tokens (tuned in Milestone 4).
    CHUNK_TOKEN_ESTIMATE_MULTIPLIER: float = 1.0

    @field_validator("CHUNK_MAX_TOKENS")
    @classmethod
    def chunk_size_in_range(cls, v: int) -> int:
        if not 64 <= v <= 2048:
            raise ValueError("CHUNK_MAX_TOKENS must be between 64 and 2048")
        return v

    @field_validator("CHUNK_TOKEN_ESTIMATE_MULTIPLIER")
    @classmethod
    def multiplier_in_range(cls, v: float) -> float:
        if not 0.5 <= v <= 4.0:
            raise ValueError("CHUNK_TOKEN_ESTIMATE_MULTIPLIER must be between 0.5 and 4.0")
        return v

    @field_validator("FRONTEND_URL", "BACKEND_URL")
    @classmethod
    def strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @model_validator(mode="after")
    def enforce_production_safety(self) -> "Settings":
        """Refuse to start in production with development-grade security settings."""
        if self.ENVIRONMENT != "production":
            return self
        problems = []
        if self.SECRET_KEY == INSECURE_DEFAULT_SECRET_KEY or len(self.SECRET_KEY) < 32:
            problems.append("SECRET_KEY must be set to a random value of at least 32 characters")
        if self.SECRET_KEY.startswith("replace-with"):
            problems.append("SECRET_KEY still contains the .env.example placeholder")
        if self.DEBUG:
            problems.append("DEBUG must be false")
        if self.DATABASE_ECHO:
            problems.append("DATABASE_ECHO must be false")
        if not self.GITHUB_WEBHOOK_SECRET:
            problems.append("GITHUB_WEBHOOK_SECRET must be set")
        missing = [name for name in ("GITHUB_APP_ID", "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET")
                   if not getattr(self, name)]
        if missing:
            problems.append(", ".join(missing) + " must be set")
        if not (self.GITHUB_PRIVATE_KEY or self.GITHUB_PRIVATE_KEY_PATH):
            problems.append("GITHUB_PRIVATE_KEY or GITHUB_PRIVATE_KEY_PATH must be set")
        # The session cookie is only marked Secure over https.
        for name in ("FRONTEND_URL", "BACKEND_URL"):
            if not getattr(self, name).startswith("https://"):
                problems.append(f"{name} must use https")
        if any(o == "*" or not o.startswith("https://") for o in self.BACKEND_CORS_ORIGINS):
            problems.append("BACKEND_CORS_ORIGINS must list explicit https origins")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self


settings = Settings()
